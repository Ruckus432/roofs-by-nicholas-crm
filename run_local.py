"""Runs the CRM on this computer. Started by "Start CRM.bat" (Windows).

- Data is kept in instance/crm.db
- A dated copy goes into backups/ each time the app starts (the last 30 are kept)
- Phones and tablets on the same Wi-Fi can open it at the address printed below
"""
import os
import shutil
import socket
import sys
import threading
import webbrowser
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = int(os.environ.get("PORT", "5000"))
KEEP_BACKUPS = 30


def backup_database():
    db = os.path.join(HERE, "instance", "crm.db")
    if not os.path.exists(db):
        return None
    folder = os.path.join(HERE, "backups")
    os.makedirs(folder, exist_ok=True)
    dest = os.path.join(folder, f"crm-{datetime.now():%Y-%m-%d_%H%M}.db")
    shutil.copy2(db, dest)
    old = sorted(f for f in os.listdir(folder) if f.startswith("crm-") and f.endswith(".db"))
    for name in old[:-KEEP_BACKUPS]:
        os.remove(os.path.join(folder, name))
    return dest


def lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))  # no traffic is sent
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return None


def port_in_use():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("0.0.0.0", PORT))
        return False
    except OSError:
        return True
    finally:
        s.close()


def main():
    os.chdir(HERE)
    sys.path.insert(0, HERE)
    os.environ.setdefault("TZ", "America/Chicago")

    if port_in_use():
        print()
        print("  =============================================")
        print("   The CRM is ALREADY RUNNING from an earlier start,")
        print("   so this new copy can't start. Your browser would")
        print("   keep showing the old version.")
        print()
        print("   To restart it:")
        print("     1. Close every black \"Roofs by Nicholas CRM\" window.")
        print("     2. If that doesn't do it, restart the computer.")
        print("     3. Double-click Start CRM again.")
        print("  =============================================")
        print()
        sys.exit(1)

    saved = backup_database()

    from waitress import serve
    from app import create_app

    app = create_app()
    ip = lan_ip()
    print()
    print("  =============================================")
    print("   Roofs by Nicholas CRM is running")
    print(f"   On this computer:   http://localhost:{PORT}")
    if ip:
        print(f"   Phone on your Wi-Fi: http://{ip}:{PORT}")
    if saved:
        print(f"   Backup saved:        backups\\{os.path.basename(saved)}")
    print("   Keep this window open while you use the CRM.")
    print("   Close it to stop the CRM.")
    print("  =============================================")
    print()
    if "--no-browser" not in sys.argv:
        threading.Timer(1.5, lambda: webbrowser.open(f"http://localhost:{PORT}")).start()
    serve(app, host="0.0.0.0", port=PORT, threads=8)


if __name__ == "__main__":
    main()
