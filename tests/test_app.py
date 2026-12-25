import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from fastapi.testclient import TestClient
from app import create_app

class Common(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.db=Path(self.tmp.name)/"data.db"
        self.c=TestClient(create_app(self.db))
        self.headers={"X-Impulso-Write":"1"}
    def tearDown(self):
        self.c.close()
        self.tmp.cleanup()
    def post(self,url,body):
        return self.c.post("/api/"+url,json=body,headers=self.headers)
    def material(self,name="PLA",stock=100):
        m=self.post("materials",{"name":name,"unit":"g"}).json()["id"]
        if stock: self.assertEqual(self.post(f"materials/{m}/movements",{"delta":stock,"reason":"Ingreso"}).status_code,200)
        return m
    def order(self,items):
        return self.post("orders",{"name":"Ficticio","items":[{"material_id":m,"qty":q} for m,q in items]}).json()["id"]
    def trans(self,o,action):
        return self.post(f"orders/{o}/transition",{"action":action})
    def stock(self,m):
        row=next(r for r in self.c.get("/api/materials").json() if r["id"]==m)
        return row["stock"],row["reserved"],row["available"]

class Functional(Common):
    def test_consumption(self):
        m=self.material();o=self.order([(m,40)])
        self.assertEqual(self.trans(o,"reserve").status_code,200)
        self.assertEqual(self.stock(m),(100,40,60))
        self.assertEqual(self.trans(o,"complete").status_code,200)
        self.assertEqual(self.stock(m),(60,0,60))
        self.assertEqual(len(self.c.get("/api/movements").json()),3)
    def test_cancel(self):
        m=self.material();o=self.order([(m,40)])
        self.trans(o,"reserve")
        self.assertEqual(self.trans(o,"cancel").status_code,200)
        self.assertEqual(self.stock(m),(100,0,100))
    def test_pending_cancel(self):
        m=self.material();o=self.order([(m,100)])
        self.assertEqual(self.trans(o,"cancel").status_code,200)
        self.assertEqual(self.stock(m),(100,0,100))
    def test_ingress_and_egress(self):
        m=self.material()
        self.assertEqual(self.post(f"materials/{m}/movements",{"delta":-10,"reason":"Ajuste"}).status_code,200)
        self.assertEqual(self.stock(m),(90,0,90))
    def test_multiple_items(self):
        a,b=self.material("A"),self.material("B")
        o=self.order([(a,7),(b,11)])
        self.trans(o,"reserve");self.trans(o,"complete")
        self.assertEqual(self.stock(a),(93,0,93))
        self.assertEqual(self.stock(b),(89,0,89))

class Adversarial(Common):
    def test_atomic_rollback(self):
        a,b=self.material("A"),self.material("B",1)
        o=self.order([(a,9),(b,2)])
        self.assertEqual(self.trans(o,"reserve").status_code,409)
        self.assertEqual(self.stock(a),(100,0,100))
        self.assertEqual(self.stock(b),(1,0,1))
        self.assertEqual(len(self.c.get("/api/movements").json()),2)
        self.assertEqual(self.c.get("/api/orders").json()[0]["status"],"pending")
    def test_concurrent_reservations(self):
        m=self.material();a,b=self.order([(m,80)]),self.order([(m,80)])
        with ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(lambda o:self.trans(o,"reserve").status_code,[a,b]))
        self.assertEqual(sorted(results),[200,409])
        self.assertEqual(self.stock(m),(100,80,20))
    def test_double_actions(self):
        m=self.material();o=self.order([(m,20)])
        for a,status in [("complete",409),("reserve",200),("reserve",409),("complete",200),("complete",409),("cancel",409)]:
            self.assertEqual(self.trans(o,a).status_code,status)
        self.assertEqual(self.stock(m),(80,0,80))
    def test_reserved_cannot_withdraw(self):
        m=self.material();o=self.order([(m,60)]);self.trans(o,"reserve")
        self.assertEqual(self.post(f"materials/{m}/movements",{"delta":-41,"reason":"Ajuste"}).status_code,409)
        self.assertEqual(self.stock(m),(100,60,40))
    def test_invalid(self):
        m=self.material()
        for qty in [-1,0,True,2.5,"3",1000000001]:
            self.assertEqual(self.post("orders",{"name":"x","items":[{"material_id":m,"qty":qty}]}).status_code,422)
        self.assertEqual(self.post("orders",{"name":"x","items":[{"material_id":m,"qty":1},{"material_id":m,"qty":2}]}).status_code,422)
        self.assertEqual(self.post("orders",{"name":"x","items":[{"material_id":999,"qty":1}]}).status_code,404)
        self.assertEqual(self.post("materials",{"name":"PLA","unit":"kg"}).status_code,422)
        self.assertEqual(self.post("materials",{"name":"pla","unit":"g"}).status_code,409)
        self.assertEqual(self.post("materials",{"name":"   ","unit":"g"}).status_code,422)
        self.assertEqual(self.post(f"materials/{m}/movements",{"delta":1000000000,"reason":"Ajuste"}).status_code,409)
    def test_csrf_origin(self):
        body={"name":"x","unit":"g"}
        self.assertEqual(self.c.post("/api/materials",json=body).status_code,403)
        self.assertEqual(self.c.post("/api/materials",json=body,headers={**self.headers,"Origin":"https://evil.test"}).status_code,403)
        self.assertEqual(self.c.post("/api/materials",json=body,headers={**self.headers,"Sec-Fetch-Site":"cross-site"}).status_code,403)
        self.assertEqual(self.c.post("/api/materials",json=body,headers={**self.headers,"Origin":"http://testserver"}).status_code,201)

class RoundTrip(Common):
    def test_static_and_api(self):
        self.assertIn("Tu taller",self.c.get("/").text)
        self.assertEqual(self.c.get("/app.js").status_code,200)
        self.assertEqual(self.c.get("/style.css").status_code,200)
        self.assertIn("/api/orders/{oid}/transition",self.c.get("/openapi.json").json()["paths"])
    def test_restart_and_reconcile(self):
        m=self.material("Filamento",300)
        a,b=self.order([(m,60)]),self.order([(m,20)])
        self.trans(a,"reserve");self.trans(a,"complete");self.trans(b,"reserve")
        with TestClient(create_app(self.db)) as other:
            rows=other.get("/api/movements").json()
            self.assertEqual(sum(r["delta_stock"] for r in rows),240)
            self.assertEqual(sum(r["delta_reserved"] for r in rows),20)
            self.assertEqual(other.get("/api/materials").json()[0]["available"],220)

if __name__=="__main__":unittest.main()
