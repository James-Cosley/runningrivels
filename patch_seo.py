import pathlib
import re
import streamlit as st

SITE_URL = "https://runningrivels.com"
REPO_ROOT = pathlib.Path(__file__).resolve().parent
STREAMLIT_STATIC_DIR = pathlib.Path(st.__file__).parent / "static"
INDEX_PATH = STREAMLIT_STATIC_DIR / "index.html"


def patch_index_html() -> None:
    html = INDEX_PATH.read_text(encoding="utf-8")

    # 1. Replace default <title>Streamlit</title>
    html = html.replace(
        "<title>Streamlit</title>",
        "<title>Running Rivals | Match Your PR &amp; Race Weekly Mileage</title>",
    )

    # 2. Inject SEO, OpenGraph, Canonical, and Apple PWA meta tags into <head>
    seo_tags = f"""
    <meta name="description" content="Running Rivals: Match with runners near your PR across 100m to Marathon, log workouts, map routes, import Strava data, and race weekly mileage head-to-head." />
    <meta property="og:title" content="Running Rivals | Match Your PR &amp; Race Weekly Mileage" />
    <meta property="og:description" content="Match with runners near your PR, log workouts, and race weekly mileage head-to-head." />
    <meta property="og:url" content="{SITE_URL}/" />
    <meta property="og:type" content="website" />
    <meta name="apple-mobile-web-app-capable" content="yes" />
    <meta name="apple-mobile-web-app-title" content="Running Rivals" />
    <link rel="canonical" href="{SITE_URL}/" />
</head>"""

    if 'name="description"' not in html:
        html = html.replace("</head>", seo_tags)

    # 3. Replace the default Streamlit <noscript> text with Running Rivals copy
    custom_noscript = """<noscript>
      <h1>Running Rivals — Head-to-Head Running &amp; PR Tracker</h1>
      <p>Match with runners near your PR across 100m to Marathon, log workouts, map running routes, import Strava data, and race weekly mileage head-to-head. Enable JavaScript to launch the app.</p>
    </noscript>"""

    html = re.sub(r"<noscript>.*?</noscript>", custom_noscript, html, flags=re.DOTALL)

    INDEX_PATH.write_text(html, encoding="utf-8")
    print(f"Patched index.html -> {INDEX_PATH}")


def enable_static_serving_config() -> None:
    # 4. Create or update .streamlit/config.toml so Streamlit serves /app/static/*
    config_dir = REPO_ROOT / ".streamlit"
    config_dir.mkdir(parents=True, exist_ok=True)
    config_path = config_dir / "config.toml"

    if config_path.exists():
        content = config_path.read_text(encoding="utf-8")
        if "enableStaticServing" not in content:
            if "[server]" in content:
                content = content.replace("[server]", "[server]\nenableStaticServing = true", 1)
            else:
                content = content.rstrip() + "\n\n[server]\nenableStaticServing = true\n"
            config_path.write_text(content, encoding="utf-8")
    else:
        config_path.write_text("[server]\nenableStaticServing = true\n", encoding="utf-8")

    print(f"Configured static serving -> {config_path}")


def write_robots_and_sitemap() -> None:
    # 5. Create app/static/ in repo root (served at https://runningrivels.com/app/static/...)
    app_static_dir = REPO_ROOT / "static"
    app_static_dir.mkdir(parents=True, exist_ok=True)

    sitemap_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url>
    <loc>{SITE_URL}/</loc>
    <changefreq>daily</changefreq>
    <priority>1.0</priority>
  </url>
</urlset>
"""
    robots_txt = f"""User-agent: *
Allow: /
Disallow: /_stcore/
Disallow: /component/
Disallow: /media/

Sitemap: {SITE_URL}/app/static/sitemap.xml
"""

    # Write into repo's static/ (served via enableStaticServing)
    (app_static_dir / "sitemap.xml").write_text(sitemap_xml, encoding="utf-8")
    (app_static_dir / "robots.txt").write_text(robots_txt, encoding="utf-8")

    # Also write into Streamlit's internal static/ folder as fallback
    (STREAMLIT_STATIC_DIR / "sitemap.xml").write_text(sitemap_xml, encoding="utf-8")
    (STREAMLIT_STATIC_DIR / "robots.txt").write_text(robots_txt, encoding="utf-8")

    print(f"Created sitemap.xml and robots.txt -> {app_static_dir}")


if __name__ == "__main__":
    patch_index_html()
    enable_static_serving_config()
    write_robots_and_sitemap()
