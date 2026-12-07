FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Patch Streamlit's built-in index.html so crawlers see Running Rivals metadata immediately
RUN python3 -c '\
import pathlib, streamlit; \
idx = pathlib.Path(streamlit.__file__).parent / "static" / "index.html"; \
html = idx.read_text(); \
html = html.replace("<title>Streamlit</title>", "<title>Running Rivals | Find Your Rival &amp; Free Running Tracker</title>"); \
meta = """<meta name="description" content="Running Rivals: Find your running rival with AI, track daily mileage, challenge runners across schools, and convert any Athletic.net race." />\n\
<meta property="og:title" content="Running Rivals | Find Your Rival &amp; Free Running Tracker" />\n\
<meta property="og:description" content="Find your closest running rival by race PRs, track your daily mileage, and challenge runners across schools." />\n\
<meta property="og:url" content="https://www.runningrivels.com/" />\n\
<link rel="canonical" href="https://www.runningrivels.com/" />"""; \
html = html.replace("</head>", meta + "\n</head>"); \
idx.write_text(html)'

COPY . .

EXPOSE 8501

CMD ["streamlit", "run", "app.py", "--server.port=8501", "--server.address=0.0.0.0"]
