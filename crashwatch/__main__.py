import datetime
import subprocess
import sys
import threading

from . import doctor, server
from .service import Service


def main():
    url = "http://127.0.0.1:%d/" % server.PORT
    service = Service(lambda: datetime.datetime.now().astimezone(), lambda: subprocess.run(["/usr/bin/open", url]).returncode == 0)
    web = server.make(service)
    threading.Thread(target=service.run, daemon=True).start()
    print("CrashWatch is running at " + url, flush=True)
    web.serve_forever()


if __name__ == "__main__":
    sys.exit(doctor.main() if sys.argv[1:] == ["doctor"] else main())
