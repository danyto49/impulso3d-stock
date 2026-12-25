"""Impulso 3D — gestión local de pedidos y consumibles."""
from contextlib import contextmanager
from pathlib import Path
import os
import sqlite3

from fastapi import FastAPI, HTTPException, Request, Depends
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ConfigDict, StrictInt, field_validator
from typing import Literal

ROOT = Path(__file__).resolve().parent
SCHEMA = """
CREATE TABLE IF NOT EXISTS materials (
 id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
 unit TEXT NOT NULL CHECK(unit IN ('g','unidad')),
 stock INTEGER NOT NULL DEFAULT 0 CHECK(stock BETWEEN 0 AND 1000000000),
 reserved INTEGER NOT NULL DEFAULT 0 CHECK(reserved BETWEEN 0 AND stock)
);
CREATE TABLE IF NOT EXISTS orders (
 id INTEGER PRIMARY KEY, name TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','reserved','completed','cancelled')),
 created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS items (
 order_id INTEGER NOT NULL REFERENCES orders(id), material_id INTEGER NOT NULL REFERENCES materials(id),
 qty INTEGER NOT NULL CHECK(qty > 0), PRIMARY KEY(order_id,material_id)
);
CREATE TABLE IF NOT EXISTS movements (
 id INTEGER PRIMARY KEY, material_id INTEGER NOT NULL REFERENCES materials(id),
 delta_stock INTEGER NOT NULL, delta_reserved INTEGER NOT NULL,
 reason TEXT NOT NULL, order_id INTEGER REFERENCES orders(id),
 created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""

class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")
class Material(Model):
    name: str = Field(min_length=1,max_length=100)
    unit: Literal["g","unidad"]
    @field_validator("name")
    @classmethod
    def clean(cls,v):
        if not v.strip(): raise ValueError("Nombre vacío")
        return v.strip()
class Movement(Model):
    delta: StrictInt = Field(ge=-1000000000,le=1000000000)
    reason: str = Field(min_length=1,max_length=100)
    @field_validator("delta")
    @classmethod
    def nonzero(cls,v):
        if not v: raise ValueError("Movimiento nulo")
        return v
    @field_validator("reason")
    @classmethod
    def clean(cls,v):
        if not v.strip(): raise ValueError("Motivo vacío")
        return v.strip()
class Item(Model):
    material_id: StrictInt = Field(gt=0,le=2147483647)
    qty: StrictInt = Field(gt=0,le=1000000000)
class Order(Model):
    name: str = Field(min_length=1,max_length=100)
    items: list[Item] = Field(min_length=1,max_length=50)
    @field_validator("name")
    @classmethod
    def clean(cls,v):
        if not v.strip(): raise ValueError("Nombre vacío")
        return v.strip()
    @field_validator("items")
    @classmethod
    def unique(cls,v):
        if len({i.material_id for i in v}) != len(v): raise ValueError("Material duplicado")
        return v
class Transition(Model):
    action: Literal["reserve","complete","cancel"]

def create_app(db_path=None):
    db_path=Path(db_path or os.environ.get("IMPULSO_DB",ROOT/"var"/"stock.sqlite3"))
    db_path.parent.mkdir(parents=True,exist_ok=True)
    @contextmanager
    def db(write=False):
        conn=sqlite3.connect(db_path,timeout=10)
        conn.row_factory=sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            if write: conn.execute("BEGIN IMMEDIATE")
            yield conn
            if write: conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally: conn.close()
    with db() as c: c.executescript(SCHEMA)
    app=FastAPI(title="Impulso 3D | Gestión",version="1.0.0")
    def guard(request: Request):
        # Browser cross-site POSTs cannot supply this header without preflight;
        # no CORS middleware. Reject cross-site origins and fetch metadata too.
        if request.headers.get("x-impulso-write")!="1" or request.headers.get("sec-fetch-site")=="cross-site":
            raise HTTPException(403,"Operación de escritura no autorizada")
        origin=request.headers.get("origin")
        if origin and origin.rstrip("/")!=str(request.base_url).rstrip("/"):
            raise HTTPException(403,"Origen no permitido")
    def one(c,table,ident):
        row=c.execute(f"SELECT * FROM {table} WHERE id=?",(ident,)).fetchone()
        if row is None: raise HTTPException(404,"Registro no encontrado")
        return dict(row)
    def log(c,mid,stock,res,reason,oid=None):
        c.execute("INSERT INTO movements(material_id,delta_stock,delta_reserved,reason,order_id) VALUES(?,?,?,?,?)",(mid,stock,res,reason,oid))
    @app.get("/api/materials")
    def list_materials():
        with db() as c:
            return [dict(r) for r in c.execute("SELECT *, stock-reserved AS available FROM materials ORDER BY name")]
    @app.post("/api/materials",status_code=201,dependencies=[Depends(guard)])
    def create_material(body:Material):
        try:
            with db(True) as c:
                ident=c.execute("INSERT INTO materials(name,unit) VALUES(?,?)",(body.name,body.unit)).lastrowid
                return one(c,"materials",ident)
        except sqlite3.IntegrityError: raise HTTPException(409,"Ya existe ese material")
    @app.post("/api/materials/{mid}/movements",dependencies=[Depends(guard)])
    def move(mid:int,body:Movement):
        with db(True) as c:
            m=one(c,"materials",mid)
            stock=m["stock"]+body.delta
            if stock<m["reserved"] or stock>1000000000:
                raise HTTPException(409,"Stock insuficiente o límite superado")
            c.execute("UPDATE materials SET stock=? WHERE id=?",(stock,mid))
            log(c,mid,body.delta,0,body.reason)
            return one(c,"materials",mid)
    @app.get("/api/orders")
    def orders():
        with db() as c:
            result=[]
            for r in c.execute("SELECT * FROM orders ORDER BY id DESC"):
                row=dict(r)
                row["items"]=[dict(i) for i in c.execute("SELECT items.*,materials.name,materials.unit FROM items JOIN materials ON materials.id=items.material_id WHERE order_id=?",(r["id"],))]
                result.append(row)
            return result
    @app.post("/api/orders",status_code=201,dependencies=[Depends(guard)])
    def order(body:Order):
        with db(True) as c:
            for i in body.items: one(c,"materials",i.material_id)
            oid=c.execute("INSERT INTO orders(name) VALUES(?)",(body.name,)).lastrowid
            c.executemany("INSERT INTO items VALUES(?,?,?)",[(oid,i.material_id,i.qty) for i in body.items])
            return one(c,"orders",oid)
    @app.post("/api/orders/{oid}/transition",dependencies=[Depends(guard)])
    def transition(oid:int,body:Transition):
        with db(True) as c:
            o=one(c,"orders",oid); state=o["status"]; action=body.action
            allowed={("pending","reserve"):"reserved",("pending","cancel"):"cancelled",
                     ("reserved","complete"):"completed",("reserved","cancel"):"cancelled"}
            if (state,action) not in allowed: raise HTTPException(409,"Transición no permitida")
            items=c.execute("SELECT material_id,qty FROM items WHERE order_id=?",(oid,)).fetchall()
            for i in items:
                mid,q=i["material_id"],i["qty"]; m=one(c,"materials",mid)
                if action=="reserve":
                    if m["stock"]-m["reserved"]<q: raise HTTPException(409,f"Stock insuficiente: {m['name']}")
                    c.execute("UPDATE materials SET reserved=reserved+? WHERE id=?",(q,mid))
                    log(c,mid,0,q,"Reserva",oid)
                elif action=="complete":
                    c.execute("UPDATE materials SET stock=stock-?,reserved=reserved-? WHERE id=?",(q,q,mid))
                    log(c,mid,-q,-q,"Consumo",oid)
                elif state=="reserved":
                    c.execute("UPDATE materials SET reserved=reserved-? WHERE id=?",(q,mid))
                    log(c,mid,0,-q,"Liberación",oid)
            c.execute("UPDATE orders SET status=? WHERE id=?",(allowed[state,action],oid))
            return one(c,"orders",oid)
    @app.get("/api/movements")
    def movements():
        with db() as c:
            return [dict(r) for r in c.execute("SELECT movements.*,materials.name,materials.unit FROM movements JOIN materials ON materials.id=movements.material_id ORDER BY id DESC LIMIT 200")]
    app.mount("/",StaticFiles(directory=ROOT/"static",html=True),name="ui")
    return app
