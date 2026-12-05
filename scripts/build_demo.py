"""Собрать статичное демо для GitHub Pages в папку docs/.

Запуск из корня проекта:  python scripts/build_demo.py

Скрипт поднимает приложение на временной базе с тестовыми ведомостями,
сохраняет страницы как обычные HTML-файлы и переписывает ссылки на
относительные. Рабочая база data/vedomosti.db не затрагивается.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import urllib.request
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

OUT = ROOT / "docs"
PORT = 8765
DEMO_TODAY = "2026-12-07"  # понедельник: завтра 8-е — письменные и устные экзамены в одном дне
DEMO_MONTHS = {(2026, 11), (2026, 12), (2027, 1)}

BANNER = """
<div class="demo-banner">Демо на тестовых данных: «сегодня» здесь — DEMO_TODAY_TEXT. Это снимок страниц, действия не сохраняются.</div>
<div class="demo-toast" id="demo-toast" hidden>Это демо — действие не выполняется. В настоящей программе кнопка работает.</div>
<style>
  .demo-banner { background: var(--warn-bg); color: var(--warn-ink); text-align: center; font-size: 13px; font-weight: 500; padding: 8px 16px; }
  .demo-toast { position: fixed; left: 50%; bottom: 88px; transform: translateX(-50%); z-index: 60; background: var(--ink); color: var(--bg);
    padding: 12px 18px; border-radius: 999px; font-size: 14px; max-width: calc(100vw - 32px); text-align: center; box-shadow: 0 4px 16px rgba(0,0,0,.2); }
</style>
"""

SCRIPT = """
<script>
  (function () {
    var toast = document.getElementById("demo-toast"), timer;
    function show() {
      toast.hidden = false;
      clearTimeout(timer);
      timer = setTimeout(function () { toast.hidden = true; }, 2600);
    }
    window.confirm = function () { return true; };
    document.addEventListener("submit", function (e) { e.preventDefault(); show(); }, true);
    document.addEventListener("click", function (e) {
      var a = e.target.closest && e.target.closest("a[data-demo-off]");
      if (a) { e.preventDefault(); show(); }
    });
  })();
</script>
"""


def start_app(db_file: Path) -> None:
    """Запустить приложение на временной базе с тестовыми данными."""
    os.environ["VEDOMOSTI_DEMO"] = "1"
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    import app.db as db

    db.engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    db.SessionLocal = sessionmaker(bind=db.engine, autoflush=False, autocommit=False)

    from app.services import ensure_defaults, set_setting

    db.init_db()
    session = db.get_session()
    ensure_defaults(session)
    set_setting(session, "simulated_today", DEMO_TODAY)
    session.close()

    import uvicorn

    from app.main import app

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{PORT}/static/app.css", timeout=1)
            return
        except OSError:
            time.sleep(0.1)
    raise RuntimeError("Приложение не запустилось")


def target(url: str) -> str | None:
    """Имя файла для адреса приложения; None — в демо такой страницы нет."""
    path, _, query = url.partition("?")
    params = dict(p.split("=", 1) for p in query.split("&") if "=" in p)
    if path == "/":
        return "index.html"
    if path == "/calendar":
        if not query:
            return "calendar.html"
        try:
            ym = (int(params["year"]), int(params["month"]))
        except (KeyError, ValueError):
            return None
        if ym == (int(DEMO_TODAY[:4]), int(DEMO_TODAY[5:7])):
            return "calendar.html"
        return f"calendar-{ym[0]}-{ym[1]:02d}.html" if ym in DEMO_MONTHS else None
    m = re.fullmatch(r"/calendar/(\d{4})-(\d{2})-(\d{2})", path)
    if m:
        # страницы дней — только для текущего месяца демо
        return f"calendar-{m[1]}-{m[2]}-{m[3]}.html" if f"{m[1]}-{m[2]}" == DEMO_TODAY[:7] else None
    if path in {"/statements", "/upload", "/settings"}:
        return None if query else path[1:] + ".html"
    if path == "/statements/new":
        return "statements-new.html"
    m = re.fullmatch(r"/statements/(\d+)/edit", path)
    if m:
        return f"statements-{m[1]}-edit.html"
    return None


def static_version(url: str) -> str:
    data = (ROOT / "app" / url.lstrip("/")).read_bytes()
    return hashlib.sha1(data).hexdigest()[:8]


LINK = re.compile(r'\b(href|src)="(/[^"]*)"')


def convert(html: str, queue: list[str]) -> str:
    def repl(m: re.Match) -> str:
        attr, url = m[1], m[2].replace("&amp;", "&")
        if url.startswith("/static/"):
            # метка версии: после обновления демо браузер не берёт старый файл из кэша
            return f'{attr}="{url[1:]}?v={static_version(url)}"'
        name = target(url)
        if name is None:
            return f'{attr}="#" data-demo-off'
        queue.append(url)
        return f'{attr}="{name}"'

    html = LINK.sub(repl, html)
    from app.services import format_long

    banner = BANNER.replace("DEMO_TODAY_TEXT", format_long(date.fromisoformat(DEMO_TODAY)))
    html = html.replace("<body>", "<body>" + banner, 1)
    return html.replace("</body>", SCRIPT + "</body>", 1)


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="vedomosti-demo-"))
    start_app(tmp / "demo.db")

    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir()
    shutil.copytree(ROOT / "app" / "static", OUT / "static")
    (OUT / ".nojekyll").write_text("")

    queue, done = ["/"], set()
    while queue:
        url = queue.pop()
        name = target(url)
        if name is None or name in done:
            continue
        done.add(name)
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}{url}") as resp:
            html = resp.read().decode("utf-8")
        (OUT / name).write_text(convert(html, queue), encoding="utf-8")

    shutil.rmtree(tmp, ignore_errors=True)
    print(f"Готово: {len(done)} страниц в {OUT.relative_to(ROOT)}/")


if __name__ == "__main__":
    main()
