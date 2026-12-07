export default {
  async fetch(request) {
    const url = new URL(request.url);
    const originUrl = `https://YOUR-APP.streamlit.app${url.pathname}${url.search}`;

    const modifiedRequest = new Request(originUrl, {
      method: request.method,
      headers: request.headers,
      body: request.method !== "GET" && request.method !== "HEAD" ? request.body : null,
      redirect: "follow",
    });

    const response = await fetch(modifiedRequest);
    const contentType = response.headers.get("content-type") || "";

    if (!contentType.includes("text/html")) {
      return response;
    }

    let html = await response.text();
    html = html
      .replace(
        "<title>Streamlit</title>",
        "<title>Running Rivals | Find Your Rival &amp; Free Running Tracker</title>"
      )
      .replace(
        "</head>",
        `<meta name="description" content="Running Rivals: Find your running rival with AI, track daily mileage, challenge runners across schools, and convert any Athletic.net race." />
         <meta property="og:title" content="Running Rivals | Find Your Rival &amp; Free Running Tracker" />
         <meta property="og:description" content="Find your closest running rival by race PRs, track your daily mileage, and challenge runners across schools." />
         <meta property="og:url" content="https://www.runningrivels.com/" />
         <link rel="canonical" href="https://www.runningrivels.com/" />
         </head>`
      )
      .replace(
        /Reading this without a browser\?[\s\S]*?empty shell until JavaScript renders the app's content into it\./,
        "Running Rivals is a free running tracker and cross-team rivalry platform. Find your closest running rival by race PRs, log daily mileage, compare 100m to 5K times, and convert any Athletic.net cross country or track race."
      );

    return new Response(html, {
      status: response.status,
      statusText: response.statusText,
      headers: response.headers,
    });
  },
};
