import pathlib
import re
import streamlit as st

SITE_URL = "https://runningrivels.com"
STATIC_DIR = pathlib.Path(st.__file__).parent / "static"
INDEX_PATH = STATIC_DIR / "index.html"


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


def write_robots_and_sitemap() -> None:
    # 4. Generate robots.txt
    robots_txt = f"""User-agent: *
Allow: /
Disallow: /_stcore/
Disallow: /component/
Disallow: /media/

Sitemap: {SITE_URL}/sitemap.xml
"""
    robots_path = STATIC_DIR / "robots.txt"
    robots_path.write_text(robots_txt, encoding="utf-8")
    print(f"Created robots.txt -> {robots_path}")

    # 5. Generate sitemap.xml
    sitemap_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url>
    <loc>{SITE_URL}/</loc>
    <changefreq>daily</changefreq>
    <priority>1.0</priority>
  </url>
</urlset>
"""
    sitemap_path = STATIC_DIR / "sitemap.xml"
    sitemap_path.write_text(sitemap_xml, encoding="utf-8")
    print(f"Created sitemap.xml -> {sitemap_path}")


if __name__ == "__main__":
    patch_index_html()
    write_robots_and_sitemap()
