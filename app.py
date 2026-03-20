import sys, os

if sys.stdout is None:
    sys.stdout = open(os.devnull, "w")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w")
import socket

import asyncio, shutil, threading, time, subprocess
import gradio as gr
import scraper
from pathlib import Path

def pick_free_port(start=7860, end=7870, host="127.0.0.1"):
    for port in range(start, end + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind((host, port))
                return port
            except OSError:
                continue
    raise RuntimeError(f"Aucun port libre entre {start} et {end}")

def ensure_playwright_chromium():
    # dossier où se trouve l'exe (dist/ImageScraper)
    exe_dir = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).parent

    # Chromium embarqué ici :
    browsers_path = exe_dir / "ms-playwright"

    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(browsers_path)

    if not browsers_path.exists():
        raise RuntimeError(f"ms-playwright introuvable: {browsers_path} (rebuild nécessaire)")

    # test launch
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        b.close()

    return "Chromium embarqué OK "

def run_from_ui(links_text, start_num, exclude_text):
    # 1 lien par ligne
    page_urls = [l.strip() for l in (links_text or "").splitlines() if l.strip()]
    if not page_urls:
        yield "Aucun lien fourni.", None, None
        return

    exclude_set = set()
    if exclude_text and exclude_text.strip():
        exclude_set = {int(x.strip()) for x in exclude_text.split(",") if x.strip().isdigit()}

    # sorties
    out_dir = scraper.OUT_DIR
    shutil.rmtree(out_dir, ignore_errors=True)
    os.makedirs(out_dir, exist_ok=True)

    status_path = os.path.join(out_dir, "status.txt")
    with open(status_path, "w", encoding="utf-8") as f:
        f.write("Démarrage...\n")

    # worker thread (pour streamer le status)
    exc = {"err": None, "xlsx": None}

    def worker():
        try:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            _, xlsx = loop.run_until_complete(scraper.run_scraper(page_urls, int(start_num), exclude_set, out_dir, status_path))
            exc["xlsx"] = xlsx
            loop.close()
        except Exception as e:
            exc["err"] = e

    t = threading.Thread(target=worker, daemon=True)
    t.start()

    # stream status
    while t.is_alive():
        try:
            with open(status_path, "r", encoding="utf-8") as f:
                txt = f.read()[-12000:]
        except:
            txt = "Lecture status..."
        yield txt, None, None
        time.sleep(0.5)

    if exc["err"] is not None:
        yield f"Erreur  {type(exc['err']).__name__}: {exc['err']}", None, None
        return

    # zip final
    zip_name = "images_finales.zip"
    if os.path.exists(zip_name):
        os.remove(zip_name)
    shutil.make_archive("images_finales", "zip", out_dir)

    yield "Terminé ✅ ZIP prêt", zip_name, exc["xlsx"]

def main():
    # auto-install chromium si besoin
    msg = ensure_playwright_chromium()
    print(msg)

    with gr.Blocks() as demo:
        gr.Markdown("##  Image Scraper (ZenMarket / Purpose / Aonohappa)")
        links = gr.Textbox(label="Liens (1 par ligne)", lines=12, placeholder="Colle tes URLs ici...")
        start = gr.Number(label="Numéro de départ", value=150, precision=0)
        exclude = gr.Textbox(label="Exclusions (ex: 121,130)", value="")
        status = gr.Textbox(label="Progress (live)", lines=18)
        zip_out = gr.File(label="ZIP final (images)")
        excel_out = gr.File(label="Excel (infos texte)")

        btn = gr.Button(" Lancer")
        btn.click(fn=run_from_ui, inputs=[links, start, exclude], outputs=[status, zip_out, excel_out])

    # Ouvre le navigateur automatiquement
    port = pick_free_port(7860, 7870)
    demo.launch(inbrowser=True, server_name="127.0.0.1", server_port=port)

if __name__ == "__main__":
    main()
