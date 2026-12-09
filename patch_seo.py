import pathlib
import re
import streamlit as st

index_path = pathlib.Path(st.__file__).parent / "static" / "index.html"
html = index_path.read_text(encoding="utf-8")

# 1. Replace <title>Streamlit</title>
html = html.replace(
    "<title>Streamlit</title>",
    "<title>Running Rivals | Match Your PR &amp; Race Weekly Mileage</title>",
)

# 2. Inject SEO, OpenGraph, and Apple PWA meta tags into <head>
seo_tags = """
    <meta name="description" content="Running Rivals: Match with runners near your PR across 100m to Marathon, log workouts, map routes, import Strava data, and race weekly mileage head-to-head." />
    <meta property="og:title" content="Running Rivals | Match Your PR & Race Weekly Mileage" />
    <meta property="og:description" content="Match with runners near your PR, log workouts, and race weekly mileage head-to-head." />
    <meta property="og:url" content="https://runningrivels.com" />
    <meta property="og:type" content="website" />
    <meta name="apple-mobile-web-app-capable" content="yes" />
    <meta name="apple-mobile-web-app-title" content="Running Rivals" />
    <link rel="canonical" href="https://runningrivels.com" />
</head>"""

if 'name="description"' not in html:
    html = html.replace("</head>", seo_tags)

# 3. Replace the <noscript> Streamlit agent text with Running Rivals copy
custom_noscript = """<noscript>
      <h1>Running Rivals — Head-to-Head Running &amp; PR Tracker</h1>
      <p>Match with runners near your PR across 100m to Marathon, log workouts, map running routes, import Strava data, and race weekly mileage head-to-head. Enable JavaScript to launch the app.</p>
    </noscript>"""

html = re.sub(r"<noscript>.*?</noscript>", custom_noscript, html, flags=re.DOTALL)

index_path.write_text(html, encoding="utf-8")
print("Patched Streamlit index.html for Running Rivals SEO:", index_path)
