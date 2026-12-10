import pathlib
import re
import sys
import streamlit as st

# Set your brand name (case sensitive)
BRAND_NAME = "Running Rivals"

# Try to handle dependencies automatically
try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    print("Attempting to install Pillow dynamically (required for OG image generation)...")
    import subprocess
    try:
        subprocess.check_call([sys.executable, "-m", "pip", "install", "pillow"])
        from PIL import Image, ImageDraw, ImageFont
        print("Pillow installed successfully.")
    except Exception as e:
        print(f"CRITICAL ERROR: Could not install Pillow. You must add 'pillow' to your requirements.txt for Render.")
        print(f"Error details: {e}")
        sys.exit(1)

SITE_URL = "https://runningrivels.com"
REPO_ROOT = pathlib.Path(__file__).resolve().parent
STREAMLIT_STATIC_DIR = pathlib.Path(st.__file__).parent / "static"
INDEX_PATH = STREAMLIT_STATIC_DIR / "index.html"

def patch_index_html() -> None:
    html = INDEX_PATH.read_text(encoding="utf-8")

    # 1. Replace default <title>Streamlit</title>
    # Preserving the brand name Running Rivals
    html = html.replace(
        "<title>Streamlit</title>",
        f"<title>{BRAND_NAME} | Match PRs &amp; Race Weekly Mileage</title>",
    )

    # 2. Inject SEO, OpenGraph, Canonical, and Apple PWA meta tags into <head>
    seo_tags = f"""
    <meta name="description" content="{BRAND_NAME}: Match with runners near your PR across 100m to Marathon, log workouts, map routes, import Strava data, and race weekly mileage head-to-head." />
    <meta property="og:title" content="{BRAND_NAME} | Match PRs &amp; Race Weekly Mileage" />
    <meta property="og:description" content="Match with runners near your PR, log workouts, and race weekly mileage head-to-head." />
    <meta property="og:url" content="{SITE_URL}/" />
    <meta property="og:type" content="website" />
    <meta property="og:image" content="{SITE_URL}/app/static/og-preview.png" />
    <meta property="og:image:width" content="1200" />
    <meta property="og:image:height" content="630" />
    <meta name="twitter:card" content="summary_large_image" />
    <meta name="twitter:title" content="{BRAND_NAME} | Match PRs & Race Weekly Mileage" />
    <meta name="twitter:description" content="Match with runners near your PR, log workouts, and race weekly mileage head-to-head." />
    <meta name="twitter:image" content="{SITE_URL}/app/static/og-preview.png" />
    <meta name="apple-mobile-web-app-capable" content="yes" />
    <meta name="apple-mobile-web-app-title" content="{BRAND_NAME}" />
    <link rel="canonical" href="{SITE_URL}/" />
</head>"""

    if 'name="description"' not in html:
        html = html.replace("</head>", seo_tags)

    # 3. Replace the default Streamlit <noscript> text with Running Rivals copy
    custom_noscript = f"""<noscript>
      <h1>{BRAND_NAME} — Head-to-Head Running &amp; PR Tracker</h1>
      <p>Match with runners near your PR across 100m to Marathon, log workouts, map running routes, import Strava data, and race weekly mileage head-to-head. Enable JavaScript to launch the app.</p>
    </noscript>"""

    html = re.sub(r"<noscript>.*?</noscript>", custom_noscript, html, flags=re.DOTALL)

    INDEX_PATH.write_text(html, encoding="utf-8")
    print(f"Patched index.html -> {INDEX_PATH}")


def generate_hype_og_preview_image() -> None:
    # 4. Generate the 1200x630 "A+ Hype" Image
    width, height = 1200, 630
    # Very dark, matte charcoal background
    img = Image.new('RGB', (width, height), color='#0a0a0c') 
    draw = ImageDraw.Draw(img)

    # Load fonts (attempt to use higher quality if available, otherwise default)
    def load_best_font(font_names, size):
        for name in font_names:
            try:
                return ImageFont.truetype(name, size)
            except IOError:
                continue
        return ImageFont.load_default()

    # Fonts for different elements
    # Need strong, condensed fonts for this style. 
    # Render might not have 'Anton' or 'Montserrat', we prioritize them.
    font_brand_running = load_best_font(["Montserrat-Regular.ttf", "Arial.ttf"], 48)
    font_brand_rivals = load_best_font(["Anton-Regular.ttf", "Impact.ttf", "Arial Black.ttf"], 130)
    font_subtitle = load_best_font(["Montserrat-SemiBold.ttf", "Arial.ttf"], 42)
    font_meta = load_best_font(["Montserrat-Light.ttf", "Arial.ttf"], 28)

    # Color Palette
    text_white = '#ffffff'
    text_gray = '#8c91a1'
    rivals_crimson = '#d61f3c'
    rivals_glow = '#4a0b14' # Subtlest glow for background glow

    # 4a. Generate the background glow effect for "RIVALS"
    rivals_text = "RIVALS"
    # Get text bounding box (approximate)
    bbox = draw.textbbox((width // 2, height // 2), rivals_text, font=font_brand_rivals, anchor="mm")
    
    # Create a glow mask by blurring the text mask
    glow_img = Image.new('RGBA', (width, height), color=(0,0,0,0))
    glow_draw = ImageDraw.Draw(glow_img)
    # Draw the text onto the mask in glow color
    glow_draw.text((width // 2, height // 2), rivals_text, font=font_brand_rivals, fill=rivals_glow, anchor="mm")
    
    # Composite the glow onto the main image (simple blend)
    img.paste(glow_img, (0, 0), mask=glow_img)

    # 4b. Draw main text elements
    
    # Line 1: "Running" (White, sleek)
    draw.text((width // 2, 140), "Running", font=font_brand_running, fill=text_white, anchor="mm")
    
    # Line 2: "RIVALS" (Bold Crimson, large, dominant)
    draw.text((width // 2, 250), rivals_text, font=font_brand_rivals, fill=rivals_crimson, anchor="mm")

    # Line 3: Subtitle (White, clean, centered below main title)
    draw.text((width // 2, 400), "Match PRs & Race Weekly Mileage", font=font_subtitle, fill=text_white, anchor="mm")

    # Line 4: Feature bar (Gray, metadata style)
    draw.text((width // 2, 520), "PR Matcher • Log Workouts • Strava Sync • Team Leaderboards", font=font_meta, fill=text_gray, anchor="mm")

    # 4c. Save image
    app_static_dir = REPO_ROOT / "static"
    app_static_dir.mkdir(parents=True, exist_ok=True)
    
    img_filename = "og-preview.png"
    img.save(app_static_dir / img_filename)
    # Fallback/legacy save into Streamlit's build static folder
    img.save(STREAMLIT_STATIC_DIR / img_filename)
    
    print(f"Generated hype og-preview.png -> {app_static_dir}/{img_filename}")

def enable_static_serving_config() -> None:
    # 5. Create or update .streamlit/config.toml so Streamlit serves /app/static/*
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
    # 6. Create app/static/ sitemap and robots (served at SITE_URL/app/static/...)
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
    generate_hype_og_preview_image() # Generated the A+ image
    enable_static_serving_config()
    write_robots_and_sitemap()
