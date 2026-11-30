"""Servidor falso do PolyCalc para os testes do supervisor.

Lê ``polycalc.__version__`` e ``polycalc.BEHAVIOR`` da versão ativa (``PYTHONPATH=current``):
- ``ok``: responde ``/api/health`` com a versão e sai com 0 depois de ~1,5 s;
- ``migrate_then_crash``: muda a revisão do banco para ``9999`` e sai com 3 (simula migração e queda);
- ``hang``: não responde (dorme até ser encerrado).
"""

import json
import os
import sqlite3
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import polycalc

port = int(sys.argv[1])
behavior = getattr(polycalc, "BEHAVIOR", "ok")
db = os.path.join(os.environ["POLYCALC_HOME"], "polycalc.sqlite3")

if behavior == "migrate_then_crash":
    con = sqlite3.connect(db)
    con.execute("UPDATE alembic_version SET version_num = '9999'")
    con.commit()
    con.close()
    sys.exit(3)
if behavior == "hang":
    time.sleep(60)
    sys.exit(0)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        body = json.dumps({"version": polycalc.__version__}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


server = HTTPServer(("127.0.0.1", port), Handler)
threading.Timer(1.5, server.shutdown).start()
server.serve_forever()
sys.exit(0)
