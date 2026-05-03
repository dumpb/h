"""
System tray wrapper for the Hotel Management System.
Run this instead of app.py for tray icon mode.
"""
import threading
import webbrowser
import sys
import os

def create_tray():
    try:
        import pystray
        from PIL import Image, ImageDraw
    except ImportError:
        print("[INFO] pystray/Pillow non installes. Mode console...")
        print("[INFO] Pour le mode tray: pip install pystray Pillow")
        from app import app, load_config
        cfg = load_config()
        app.run(host=cfg.get('host', '0.0.0.0'), port=int(cfg.get('port', 5000)),
                threaded=True, debug=False)
        return

    from app import app, load_config, configure_firewall, start_mdns

    cfg = load_config()
    host = cfg.get('host', '0.0.0.0')
    port = int(cfg.get('port', 5000))
    server_thread = None
    server_running = False
    zc = None
    zc_info = None

    def create_icon_image():
        img = Image.new('RGB', (64, 64), '#1E2535')
        draw = ImageDraw.Draw(img)
        draw.polygon([
            (32, 4), (40, 24), (60, 24), (44, 36),
            (50, 56), (32, 44), (14, 56), (20, 36),
            (4, 24), (24, 24)
        ], fill='#C5973A')
        return img

    def start_server():
        nonlocal server_thread, server_running, zc, zc_info
        if server_running:
            return
        server_running = True

        configure_firewall()
        zc, zc_info = start_mdns(port)

        def run():
            app.run(host=host, port=port, threaded=True, debug=False, use_reloader=False)

        server_thread = threading.Thread(target=run, daemon=True)
        server_thread.start()
        print(f"  Serveur demarre sur http://{host}:{port}")

    def open_browser(icon, item):
        webbrowser.open(f'http://localhost:{port}/')

    def on_quit(icon, item):
        nonlocal zc, zc_info
        if zc and zc_info:
            try:
                zc.unregister_service(zc_info)
                zc.close()
            except Exception:
                pass
        icon.stop()

    menu = pystray.Menu(
        pystray.MenuItem('Ouvrir le navigateur', open_browser, default=True),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem('Quitter', on_quit)
    )

    icon = pystray.Icon('hotel_system', create_icon_image(), 'Hotel System', menu)

    print("=" * 50)
    print("  Systeme de Gestion Hoteliere (Mode Tray)")
    print(f"  Serveur sur http://{host}:{port}")
    print("  Minimise dans la barre systeme")
    print("=" * 50)

    start_server()
    icon.run()


if __name__ == '__main__':
    create_tray()
