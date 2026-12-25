"""Carga datos ficticios en una base nueva. Nunca pisa una existente."""
import argparse
from pathlib import Path
from fastapi.testclient import TestClient
from app import create_app, ROOT

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--db",type=Path,default=ROOT/"var"/"demo.sqlite3")
    args=p.parse_args()
    path=args.db
    path.parent.mkdir(parents=True,exist_ok=True)
    # Exclusive creation avoids race with another invocation.
    try: path.touch(exist_ok=False)
    except FileExistsError: p.error("La base ya existe; elegí una ruta nueva.")
    with TestClient(create_app(path)) as c:
        def post(url,body):
            r=c.post("/api/"+url,json=body,headers={"X-Impulso-Write":"1"})
            r.raise_for_status()
            return r.json()
        a=post("materials",{"name":"PLA blanco (demo)","unit":"g"})["id"]
        b=post("materials",{"name":"Caja pequeña (demo)","unit":"unidad"})["id"]
        for mid,amount in [(a,2000),(b,10)]:
            post(f"materials/{mid}/movements",{"delta":amount,"reason":"Stock inicial ficticio"})
        oid=post("orders",{"name":"Juego de organizadores (demo)","items":[{"material_id":a,"qty":220},{"material_id":b,"qty":1}]})["id"]
        post(f"orders/{oid}/transition",{"action":"reserve"})
        post("orders",{"name":"Porta macetas (demo)","items":[{"material_id":a,"qty":340}]})
    print(f"Base de demostración preparada: {path}")

if __name__=="__main__":main()
