import os, re, csv, hashlib, asyncio
from urllib.parse import urlparse, unquote
import requests
import openpyxl
from playwright.async_api import async_playwright

# ---------------------------------------------------------------------------
# Traduction japonais → français
# ---------------------------------------------------------------------------
_WATCH_DICT = {
    # Mouvements
    "自動巻き": "Automatique", "オートマ": "Automatique", "自動": "Automatique",
    "手巻き": "Remontage manuel", "手巻": "Remontage manuel",
    "クォーツ": "Quartz", "クオーツ": "Quartz",
    # Matières
    "ステンレス": "Acier inoxydable", "ＳＳ": "Acier inoxydable", "SS": "Acier inoxydable",
    "チタン": "Titane",
    "ゴールド": "Or", "イエローゴールド": "Or jaune",
    "ピンクゴールド": "Or rose", "ローズゴールド": "Or rose",
    "ホワイトゴールド": "Or blanc",
    "レザー": "Cuir", "革": "Cuir", "皮": "Cuir",
    "ラバー": "Caoutchouc", "ラバーベルト": "Bracelet caoutchouc",
    "セラミック": "Céramique",
    "ナイロン": "Nylon",
    "ケース": "Boîtier", "ブレス": "Bracelet", "ブレスレット": "Bracelet",
    "ベゼル": "Lunette",
    # Accessoires
    "保証書": "Certificat de garantie", "保証カード": "Carte de garantie",
    "箱": "Boîte", "ボックス": "Boîte", "ケース": "Étui",
    "取扱説明書": "Notice d'utilisation", "説明書": "Notice",
    "タグ": "Étiquette",
    "ピクトグラム": "Pictogramme", "ピクトグラムカード": "Carte pictogramme",
    "クロノメータカード": "Carte chronomètre", "クロノメーターカード": "Carte chronomètre",
    "当店の時計ケース": "Étui montre de notre boutique",
    "箱なし": "Sans boîte",
}

_translate_cache: dict = {}

def _has_japanese(text: str) -> bool:
    return bool(re.search(r'[\u3040-\u30ff\u4e00-\u9fff\uff01-\uff9f]', text))

def translate_ja(text: str) -> str:
    if not text or not _has_japanese(text):
        return text
    if text in _translate_cache:
        return _translate_cache[text]

    # 1. Remplacement par le dictionnaire
    result = text
    for jp, fr in _WATCH_DICT.items():
        result = result.replace(jp, fr)

    # 2. Si du japonais reste → Google Translate
    if _has_japanese(result):
        try:
            from deep_translator import GoogleTranslator
            result = GoogleTranslator(source='ja', target='fr').translate(result) or result
        except Exception:
            pass  # On garde le texte partiellement traduit

    _translate_cache[text] = result
    return result

OUT_DIR = "downloads"
NAV_TIMEOUT_MS = 60_000
WAIT_AFTER_LOAD_MS = 7000
SLEEP_BETWEEN_PAGES = 1.0
MIN_BYTES = 5_000

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/121.0.0.0 Safari/537.36"
)

def site_type(page_url: str) -> str:
    host = urlparse(page_url).netloc.lower()
    if "purpose-shop.jp" in host:
        return "purpose"
    if "zenmarket.jp" in host:
        return "zenmarket"
    if "aonohappa.jp" in host:
        return "aonohappa"
    if "purposevintagejapan.com" in host:
        return "purposevintage"
    return "other"

PURPOSE_KEEP = re.compile(r"^\d{8}-\d{2}\.jpg$", re.IGNORECASE)
ZEN_KEEP = re.compile(r"^\d{10}\.jpg$", re.IGNORECASE)

def aonohappa_product_id(page_url: str):
    m = re.search(r"/products/(\d+)", page_url)
    return m.group(1) if m else None
def shopify_product_id(page_url: str):
    m = re.search(r"/products/(\d+)", page_url)
    return m.group(1) if m else None

def should_keep_image(page_url: str, filename: str, content_type: str, img_url: str) -> bool:
    name = os.path.basename(filename).lower()
    st = site_type(page_url)

    if st == "purpose":
        return bool(PURPOSE_KEEP.match(name))

    if st == "zenmarket":
        return bool(ZEN_KEEP.match(name))
    
    if st == "purposevintage":
        return False
    
    if st == "aonohappa":
        u = (img_url or "").lower()
        pid = aonohappa_product_id(page_url)
        if not pid:
            return False
        if "/cdn/shop/files/" not in u:
            return False
        if not re.search(r"\.(jpg|jpeg|png|webp|avif)(\?|$)", u):
            return False
        if f"/{pid}-" not in u:
            return False
        return True

    return True

def safe_slug(s, max_len=160):
    s = unquote(s or "")
    s = re.sub(r"[^\w\-\.]+", "_", s)
    s = re.sub(r"_+", "_", s).strip("_")
    return s[:max_len] if s else "file"

def guess_ext(ct):
    ct = (ct or "").split(";")[0].strip().lower()
    return {
        "image/jpeg": ".jpg",
        "image/jpg": ".jpg",
        "image/png": ".png",
        "image/webp": ".webp",
        "image/gif": ".gif",
        "image/avif": ".avif",
        "image/svg+xml": ".svg",
        "image/x-icon": ".ico",
    }.get(ct, ".img")

def unique_path(path):
    if not os.path.exists(path):
        return path
    root, ext = os.path.splitext(path)
    i = 2
    while os.path.exists(f"{root}_{i}{ext}"):
        i += 1
    return f"{root}_{i}{ext}"

def is_noise(url: str) -> bool:
    u = url.lower()
    bad = [
        "analytics", "adsct", "doubleclick", "fonts.gstatic",
        "googlelogo", "zencaptcha", "/img/social/", "favicon",
        "twitter", "t.co/", "gtm", "googletagmanager"
    ]
    return any(b in u for b in bad)

def filename_for(url: str, content_type: str) -> str:
    base = os.path.basename(urlparse(url).path)
    base = safe_slug(base) if base else ""
    ext = os.path.splitext(base)[1].lower() if base else ""
    if not ext:
        ext = guess_ext(content_type)
    if not base:
        h = hashlib.sha1(url.encode("utf-8")).hexdigest()[:12]
        base = f"img_{h}{ext}"
    elif os.path.splitext(base)[1] == "":
        base = f"{base}{ext}"
    return base

def rename_images_in_site_folder(site_dir: str, site_num: int):
    files = []
    for fn in os.listdir(site_dir):
        p = os.path.join(site_dir, fn)
        if os.path.isfile(p):
            files.append(p)

    suffix_re = re.compile(r"-(\d+)(?=\.[A-Za-z0-9]+$)")
    number_re = re.compile(r"(\d+)")

    def sort_key(p):
        name = os.path.basename(p)
        m = suffix_re.search(name)
        if m:
            return (0, int(m.group(1)), name.lower())
        m = number_re.search(name)
        if m:
            return (1, int(m.group(1)), name.lower())
        return (2, name.lower())

    files.sort(key=sort_key)

    for idx, old_path in enumerate(files, start=1):
        ext = os.path.splitext(old_path)[1].lower()
        new_name = f"{site_num}_{idx}{ext}"
        new_path = os.path.join(site_dir, new_name)
        if os.path.exists(new_path):
            j = 2
            while os.path.exists(os.path.join(site_dir, f"{site_num}_{idx}_{j}{ext}")):
                j += 1
            new_path = os.path.join(site_dir, f"{site_num}_{idx}_{j}{ext}")
        os.rename(old_path, new_path)

def append_status(status_path: str, msg: str):
    with open(status_path, "a", encoding="utf-8") as f:
        f.write(msg + "\n")

async def extract_text_info(page, page_url: str) -> dict:
    result = {}
    st = site_type(page_url)

    # --- Zenmarket : extraction spécifique ---
    if st == "zenmarket":
        try:
            raw_pairs = await page.evaluate("""
                () => {
                    const res = {};
                    const descEl = document.querySelector('#txtItemDescription');
                    if (!descEl) return res;
                    const text = descEl.innerText;
                    const re = /\\[([^\\]]+)\\]\\s*([^[\\n\\r]*)/g;
                    let match;
                    while ((match = re.exec(text)) !== null) {
                        const key = match[1].trim().toLowerCase();
                        const val = match[2].trim();
                        if (key && val) res[key] = val;
                    }
                    return res;
                }
            """)
            if raw_pairs:
                def find_val(keywords):
                    for k, v in raw_pairs.items():
                        for kw in keywords:
                            if kw in k:
                                return v
                    return ""

                result['Modèle']        = find_val(['modèle', 'model'])
                result['Référence']     = find_val(['numéro de modèle', 'référence', 'ref'])
                result['Matière']       = find_val(['boîtier', 'matière', 'boitier'])
                result['Mouvement']     = find_val(['mouvement'])
                result['Contenu livré'] = find_val(['accessoires', 'contenu'])

                # Diamètre : extrait du champ Dimensions
                dim_val = find_val(['dimensions', 'diamètre'])
                if dim_val:
                    m = re.search(r'(?:largeur|diamètre|diam)[^\d]*(\d+[\.,]?\d*\s*mm)', dim_val, re.IGNORECASE)
                    if not m:
                        m = re.search(r'(\d+[\.,]?\d*\s*mm)', dim_val)
                    result['Diamètre'] = m.group(1) if m else dim_val[:50]
                else:
                    result['Diamètre'] = ""

        except Exception:
            pass
        return result

    # --- Purpose : extraction spécifique ---
    if st == "purpose":
        try:
            raw_pairs = await page.evaluate("""
                () => {
                    function normFW(s) {
                        // Convertit chiffres/lettres pleine largeur en ASCII
                        return s.replace(/[！-～]/g, c => String.fromCharCode(c.charCodeAt(0) - 0xFEE0));
                    }
                    const res = {};
                    // Titre
                    const h2 = document.querySelector('h2.item-detail-title');
                    if (h2) res['__title'] = h2.innerText.trim();
                    // Paires clé/valeur
                    document.querySelectorAll('.detail-list-child').forEach(block => {
                        const keyEl = block.querySelector('h4.article-title1');
                        const valEl = block.querySelector('.accordion-content1 p');
                        if (keyEl && valEl) {
                            const k = keyEl.innerText.trim().toLowerCase();
                            const v = normFW(valEl.innerText.trim().replace(/\\s+/g, ' '));
                            if (k && v) res[k] = v;
                        }
                    });
                    return res;
                }
            """)
            if raw_pairs:
                def find_val(keywords):
                    for k, v in raw_pairs.items():
                        for kw in keywords:
                            if kw in k:
                                return v
                    return ""

                result['Modèle']        = raw_pairs.get('__title', '')
                result['Référence']     = find_val(['ref number', 'référence', 'ref'])
                result['Matière']       = translate_ja(find_val(['material', 'matière']))
                result['Mouvement']     = translate_ja(find_val(['movement', 'mouvement']))
                result['Contenu livré'] = translate_ja(find_val(['accessories', 'accessoires']))

                # Diamètre : champ Size, on extrait la largeur horizontale (横)
                size_val = find_val(['size', 'taille'])
                if size_val:
                    m = re.search(r'(?:横|width|diam)[^\d]*(\d+[\.,]?\d*\s*mm)', size_val, re.IGNORECASE)
                    if not m:
                        m = re.search(r'(\d+[\.,]?\d*\s*mm)', size_val)
                    result['Diamètre'] = m.group(1) if m else size_val[:50]
                else:
                    result['Diamètre'] = ""

        except Exception:
            pass
        return result

    # --- Aonohappa : extraction spécifique ---
    if st == "aonohappa":
        try:
            raw_pairs = await page.evaluate("""
                () => {
                    const res = {};
                    // Titre depuis h2.h1
                    const h2 = document.querySelector('h2.h1');
                    if (h2) res['__title'] = h2.innerText.trim();
                    // Table th/td dans .rank_table_list
                    document.querySelectorAll('.rank_table_list table tr').forEach(tr => {
                        const th = tr.querySelector('th');
                        const td = tr.querySelector('td');
                        if (th && td) {
                            const k = th.innerText.trim().toLowerCase();
                            const v = td.innerText.trim().replace(/\\s+/g, ' ');
                            if (k && v) res[k] = v;
                        }
                    });
                    return res;
                }
            """)
            if raw_pairs:
                def find_val(keywords):
                    for k, v in raw_pairs.items():
                        for kw in keywords:
                            if kw in k:
                                return v
                    return ""

                result['Modèle']        = raw_pairs.get('__title', '')
                result['Référence']     = find_val(['ref number', 'référence', 'ref'])
                result['Matière']       = find_val(['material', 'matière'])
                result['Mouvement']     = find_val(['movement', 'mouvement'])
                result['Contenu livré'] = find_val(['accessories', 'accessoires', 'contenu'])

                # Diamètre : extrait de "case size"
                dim_val = find_val(['case size', 'diamètre', 'dimensions'])
                if dim_val:
                    m = re.search(r'(\d+[\.,]?\d*\s*mm)', dim_val, re.IGNORECASE)
                    result['Diamètre'] = m.group(1) if m else dim_val[:50]
                else:
                    result['Diamètre'] = ""

        except Exception:
            pass
        return result

    # 1. JSON-LD Product structured data (fonctionne bien sur Shopify)
    try:
        json_ld = await page.evaluate("""
            () => {
                const scripts = document.querySelectorAll('script[type="application/ld+json"]');
                for (const s of scripts) {
                    try {
                        const d = JSON.parse(s.textContent);
                        if (d['@type'] === 'Product') return d;
                        if (Array.isArray(d['@graph'])) {
                            const p = d['@graph'].find(x => x['@type'] === 'Product');
                            if (p) return p;
                        }
                    } catch(e) {}
                }
                return null;
            }
        """)
        if json_ld:
            if json_ld.get('name'):
                result['Titre'] = json_ld['name']
            offers = json_ld.get('offers', {})
            if isinstance(offers, list):
                offers = offers[0] if offers else {}
            if isinstance(offers, dict) and offers.get('price'):
                result['Prix'] = f"{offers['price']} {offers.get('priceCurrency', '')}".strip()
    except Exception:
        pass

    # 2. Paires clé/valeur depuis les tableaux et listes de définition
    try:
        kv_pairs = await page.evaluate("""
            () => {
                const pairs = {};

                // <dl><dt>clé</dt><dd>valeur</dd></dl>
                document.querySelectorAll('dl').forEach(dl => {
                    const dts = [...dl.querySelectorAll('dt')];
                    const dds = [...dl.querySelectorAll('dd')];
                    dts.forEach((dt, i) => {
                        const k = dt.innerText.trim().replace(/:$/, '');
                        const v = dds[i] ? dds[i].innerText.trim() : '';
                        if (k && v && k.length < 80) pairs[k] = v;
                    });
                });

                // <table> avec 2 colonnes (clé / valeur)
                document.querySelectorAll('table tr').forEach(tr => {
                    const cells = [...tr.querySelectorAll('th, td')];
                    if (cells.length === 2) {
                        const k = cells[0].innerText.trim().replace(/:$/, '');
                        const v = cells[1].innerText.trim();
                        if (k && v && k.length < 80) pairs[k] = v;
                    }
                });

                return pairs;
            }
        """)
        if kv_pairs:
            result.update(kv_pairs)
    except Exception:
        pass

    # 3. Fallback : titre de la page
    if 'Titre' not in result:
        try:
            result['Titre'] = await page.title()
        except Exception:
            pass

    return result


def write_excel(rows: list, path: str):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Produits"

    fixed = ["N° Site", "URL"]
    other_keys = []
    for row in rows:
        for k in row:
            if k not in fixed and k not in other_keys:
                other_keys.append(k)

    headers = fixed + other_keys
    ws.append(headers)

    for row in rows:
        ws.append([row.get(h, "") for h in headers])

    for col in ws.columns:
        max_len = max((len(str(cell.value or "")) for cell in col), default=0)
        ws.column_dimensions[col[0].column_letter].width = min(max_len + 2, 60)

    wb.save(path)

async def run_scraper(page_urls, start_num: int, exclude_set: set[int], out_dir: str, status_path: str):
    os.makedirs(out_dir, exist_ok=True)
    total = len(page_urls)
    page_index = 0
    site_num = start_num
    text_rows = []

    log_csv_path = os.path.join(out_dir, "log.csv")
    with open(log_csv_path, "w", newline="", encoding="utf-8") as logf:
        writer = csv.writer(logf)
        writer.writerow(["site_num", "page_url", "img_url", "status", "detail"])

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True, args=["--disable-gpu"])

            for page_url in page_urls:
                if not page_url or not page_url.strip():
                    continue

                page_index += 1
                while site_num in exclude_set:
                    append_status(status_path, f"[skip] site_{site_num} (exclusion)")
                    writer.writerow([site_num, "", "", "SKIP_EXCLUDE", ""])
                    site_num += 1

                i = site_num
                site_num += 1

                page_dir = os.path.join(out_dir, f"site_{i}")
                os.makedirs(page_dir, exist_ok=True)

                append_status(status_path, f"\n[{page_index}/{total}] site_{i} -> {page_url}")
                writer.writerow([i, page_url, "", "PAGE_START", ""])

                context = await browser.new_context(
                    user_agent=USER_AGENT,
                    locale="fr-FR",
                    viewport={"width": 1280, "height": 800},
                )
                page = await context.new_page()

                seen = set()
                downloaded = 0

                async def on_response(resp):
                    nonlocal downloaded
                    try:
                        if not resp.ok:
                            return
                        ct = (resp.headers or {}).get("content-type", "").lower()
                        if not ct.startswith("image/"):
                            return

                        url = resp.url
                        if url in seen or is_noise(url):
                            return

                        data = await resp.body()
                        if MIN_BYTES and len(data) < MIN_BYTES:
                            return

                        name = filename_for(url, ct)
                        if not should_keep_image(page_url, name, ct, url):
                            return

                        path = unique_path(os.path.join(page_dir, name))
                        with open(path, "wb") as f:
                            f.write(data)

                        seen.add(url)
                        downloaded += 1
                        writer.writerow([i, page_url, url, "OK_NET", path])

                        if downloaded % 5 == 0:
                            append_status(status_path, f"   ... {downloaded} images")

                    except Exception as e:
                        writer.writerow([i, page_url, getattr(resp, "url", ""), "FAIL_NET", str(e)])

                page.on("response", on_response)

                try:
                    await page.goto(page_url, wait_until="networkidle", timeout=NAV_TIMEOUT_MS)
                    await page.evaluate("window.scrollTo(0, document.body.scrollHeight * 0.25)")
                    await page.wait_for_timeout(800)
                    await page.evaluate("window.scrollTo(0, document.body.scrollHeight * 0.60)")
                    await page.wait_for_timeout(800)
                    await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                    await page.wait_for_timeout(WAIT_AFTER_LOAD_MS)

                    append_status(status_path, f"   page chargée | images (réseau): {downloaded}")

                    # Extraction texte
                    try:
                        text_info = await extract_text_info(page, page_url)
                        contenu = text_info.get('Contenu livré', '').strip()
                        if not contenu or contenu.lower() in ('aucun', 'aucune', '-'):
                            text_info['Contenu livré'] = "Pochette de transport, certificat d'horloger"
                        elif "certificat d'horloger" not in contenu.lower():
                            text_info['Contenu livré'] = contenu + ", Certificat d'horloger"
                        text_rows.append({"N° Site": i, "URL": page_url, **text_info})
                        append_status(status_path, f"   infos texte: {len(text_info)} champs récupérés")
                    except Exception as e:
                        append_status(status_path, f"   infos texte: erreur ({e})")

                    if site_type(page_url) == "purposevintage":
                        masters = await page.eval_on_selector_all(
                            "img.rimage__img",
                            """(imgs) => imgs.map(img => img.getAttribute("data-master")).filter(Boolean)"""
                        )

                        pid = shopify_product_id(page_url)
                        if not pid:
                            append_status(status_path, "    PV: product id introuvable")
                        else:
                            # normalise + force 1200 + dédoublonne
                            clean = []
                            for u in masters:
                                u = u.strip()
                                if u.startswith("//"):
                                    u = "https:" + u
                                u = u.replace("{width}", "1200")
                                if pid not in u:
                                    continue
                                clean.append(u)

                            clean = list(dict.fromkeys(clean))  # dedupe

                            sess = requests.Session()
                            sess.headers.update({"User-Agent": USER_AGENT})

                            for abs_u in clean:
                                try:
                                    if abs_u in seen or is_noise(abs_u):
                                        continue

                                    r = sess.get(abs_u, timeout=30)
                                    if not r.ok:
                                        continue

                                    ct2 = r.headers.get("content-type", "").lower()
                                    if not ct2.startswith("image/"):
                                        continue

                                    if MIN_BYTES and len(r.content) < MIN_BYTES:
                                        continue

                                    name2 = filename_for(abs_u, ct2)
                                    path2 = unique_path(os.path.join(page_dir, name2))
                                    with open(path2, "wb") as f:
                                        f.write(r.content)

                                    seen.add(abs_u)
                                    downloaded += 1
                                    writer.writerow([i, page_url, abs_u, "OK_PV_1200", path2])

                                except Exception as e:
                                    writer.writerow([i, page_url, abs_u, "FAIL_PV_1200", str(e)])

                            append_status(status_path, f"   PV 1200px téléchargées: {len(clean)}")


                    # AONOHAPPA srcset thumbnails
                    if site_type(page_url) == "aonohappa":
                        urls = await page.eval_on_selector_all(
                            "img.product__slider-thumbnail",
                            """(imgs) => {
                                const out = [];
                                for (const img of imgs) {
                                    const srcset =
                                        img.getAttribute('data-srcset') ||
                                        img.getAttribute('srcset') || '';
                                    const parts = srcset.split(',').map(x => x.trim()).filter(Boolean);
                                    if (!parts.length) continue;
                                    const best = parts[parts.length - 1].split(' ')[0];
                                    out.push(best);
                                }
                                return out;
                            }"""
                        )
                        urls = ["https:" + u if u.startswith("//") else u for u in urls]
                        append_status(status_path, f"   AONO srcset candidates: {len(urls)}")

                        sess = requests.Session()
                        sess.headers.update({"User-Agent": USER_AGENT})
                        pid = aonohappa_product_id(page_url)

                        for abs_u in urls:
                            try:
                                if abs_u in seen or is_noise(abs_u):
                                    continue
                                if not pid or f"/{pid}-" not in abs_u.lower():
                                    continue

                                r = sess.get(abs_u, timeout=30)
                                if not r.ok:
                                    continue
                                ct2 = r.headers.get("content-type", "").lower()
                                if not ct2.startswith("image/"):
                                    continue
                                if MIN_BYTES and len(r.content) < MIN_BYTES:
                                    continue

                                name2 = filename_for(abs_u, ct2)
                                if not should_keep_image(page_url, name2, ct2, abs_u):
                                    continue

                                path2 = unique_path(os.path.join(page_dir, name2))
                                with open(path2, "wb") as f:
                                    f.write(r.content)

                                seen.add(abs_u)
                                downloaded += 1
                                writer.writerow([i, page_url, abs_u, "OK_AONO_SRCSET", path2])

                            except Exception as e:
                                writer.writerow([i, page_url, abs_u, "FAIL_AONO_SRCSET", str(e)])

                    append_status(status_path, f"   ✅ fin page | total images: {downloaded}")
                    rename_images_in_site_folder(page_dir, i)

                except Exception as e:
                    append_status(status_path, f"   ❌ Erreur page: {type(e).__name__}: {e}")
                    writer.writerow([i, page_url, "", "PAGE_ERROR", str(e)])
                finally:
                    try:
                        page.remove_listener("response", on_response)
                    except:
                        pass
                    await context.close()

                await asyncio.sleep(SLEEP_BETWEEN_PAGES)

            await browser.close()

    # Écriture du fichier Excel
    xlsx_path = os.path.join(out_dir, "info_produits.xlsx")
    if text_rows:
        write_excel(text_rows, xlsx_path)
        append_status(status_path, f"Excel sauvegardé : {xlsx_path}")
    else:
        xlsx_path = None

    append_status(status_path, "\nTerminé ✅")
    return os.path.join(out_dir, "log.csv"), xlsx_path
