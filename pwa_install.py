import streamlit as st
import streamlit.components.v1 as components


def inject_pwa_head():
    """Inject manifest.json and iPhone Home Screen meta tags into document head."""
    components.html(
        """
        <script>
        (function() {
            const doc = window.parent.document;
            if (doc.getElementById('rr-pwa-meta')) return;

            const marker = doc.createElement('meta');
            marker.id = 'rr-pwa-meta';
            marker.name = 'apple-mobile-web-app-capable';
            marker.content = 'yes';
            doc.head.appendChild(marker);

            const tags = [
                { tag: 'meta', name: 'apple-mobile-web-app-status-bar-style', content: 'black-translucent' },
                { tag: 'meta', name: 'apple-mobile-web-app-title', content: 'Running Rivals' },
                { tag: 'meta', name: 'theme-color', content: '#0f172a' },
                { tag: 'link', rel: 'manifest', href: '/app/static/manifest.json' },
                { tag: 'link', rel: 'apple-touch-icon', href: '/app/static/icon-192.png' }
            ];

            tags.forEach(t => {
                const el = doc.createElement(t.tag);
                if (t.name) el.name = t.name;
                if (t.content) el.content = t.content;
                if (t.rel) el.rel = t.rel;
                if (t.href) el.href = t.href;
                doc.head.appendChild(el);
            });
        })();
        </script>
        """,
        height=0,
    )


def render_get_app_button():
    """Render a 'Get the App' button in Streamlit with Android one-tap install or iPhone instructions."""
    inject_pwa_head()

    with st.popover("📱 Get the App"):
        st.markdown("### Install Running Rivals")
        st.caption("Add Running Rivals to your Home Screen for full-screen access—no App Store needed.")

        components.html(
            """
            <style>
                #rr-install-btn {
                    width: 100%;
                    padding: 10px 14px;
                    background: #2563eb;
                    color: #ffffff;
                    border: none;
                    border-radius: 8px;
                    font-size: 15px;
                    font-weight: 600;
                    cursor: pointer;
                    margin-bottom: 8px;
                }
                #rr-install-btn:hover { background: #1d4ed8; }
                #rr-install-msg {
                    font-family: sans-serif;
                    font-size: 13px;
                    color: #334155;
                    line-height: 1.45;
                }
            </style>
            <button id="rr-install-btn" style="display:none;">Install App (1-Tap)</button>
            <div id="rr-install-msg"></div>
            <script>
                let deferredPrompt = null;
                const btn = document.getElementById('rr-install-btn');
                const msg = document.getElementById('rr-install-msg');
                const ua = navigator.userAgent || '';
                const isIOS = /iPad|iPhone|iPod/.test(ua) && !window.MSStream;
                const isStandalone = window.matchMedia('(display-mode: standalone)').matches || window.navigator.standalone;

                if (isStandalone) {
                    msg.innerHTML = '✅ <b>Already installed!</b> You are running the app version.';
                } else if (isIOS) {
                    msg.innerHTML = '<b>On iPhone / iPad (Safari):</b><br>1. Tap the <b>Share</b> button (square with ↑) at the bottom.<br>2. Scroll down and tap <b>Add to Home Screen</b>.<br>3. Tap <b>Add</b> in the top-right corner.';
                } else {
                    msg.innerHTML = '<b>On Android (Chrome):</b> Tap the menu (⋮) → <b>Add to Home screen</b> or <b>Install app</b>.';
                }

                window.parent.addEventListener('beforeinstallprompt', (e) => {
                    e.preventDefault();
                    deferredPrompt = e;
                    btn.style.display = 'block';
                });

                btn.addEventListener('click', async () => {
                    if (!deferredPrompt) return;
                    deferredPrompt.prompt();
                    await deferredPrompt.userChoice;
                    deferredPrompt = null;
                    btn.style.display = 'none';
                });
            </script>
            """,
            height=120,
        )
