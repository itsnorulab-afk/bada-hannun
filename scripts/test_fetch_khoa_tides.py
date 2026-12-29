import importlib.util, tempfile, pathlib, json, os, datetime as dt
from unittest.mock import patch
spec=importlib.util.spec_from_file_location("tides",pathlib.Path(__file__).with_name("fetch_khoa_tides.py"))
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
d=dt.date(2026,12,29)
def row(day,kind="1",time="02:30",cm="233.4"):
    return {"predcDt":f"{day} {time}:00","extrSe":kind,"predcTdlvVl":cm}
def payload(rows,nested=False):
    obj={"header":{"resultCode":"00"},"body":{"items":{"item":rows}}}
    return {"response":obj} if nested else obj
assert m.parse(payload([row(d),row(d),row(d,"2","08:00","20"),row(d+dt.timedelta(days=1)),row(d,"1","26:00"),row(d,"1","14:00","nan"),row(d,"7","15:00")]),d)==[{"date":str(d),"time":"02:30","kind":"만조","cm":233},{"date":str(d),"time":"08:00","kind":"간조","cm":20}]
assert m.parse(payload(row(d),True),d)[0]["cm"]==233
for bad in [{"header":{"resultCode":"30"},"body":{"items":{"item":row(d)}}},{"body":None}]:
    try: m.parse(bad,d);raise AssertionError("invalid accepted")
    except ValueError: pass
with tempfile.TemporaryDirectory() as td:
    m.OUT=pathlib.Path(td)/"data"/"tides.json";m.STATIONS=pathlib.Path(td)/"stations.json"
    m.STATIONS.write_text(json.dumps({"stations":[{"code":"DT_0001","name":"인천","lat":37,"lon":126},{"code":"DT_0005","name":"부산","lat":35,"lon":129}]}))
    got=[]
    def fake_get(code,day,key):
        got.append((code,day));return payload([row(day),row(day,"2","08:00","20")])
    with patch.dict(os.environ,{"KHOA_API_KEY":"test-only"}),patch.object(m,"get",fake_get):
        m.main()
    j=json.loads(m.OUT.read_text())
    assert len(got)==6 and len(j["stations"])==2
    assert len(j["coverage"]["stationsByDate"])==3
    assert all(v==2 for v in j["coverage"]["stationsByDate"].values())
    assert "test-only" not in m.OUT.read_text()
    # A missing tomorrow must not pass.
    def fail_tomorrow(code,day,key):
        if day==dt.datetime.now(m.KST).date()+dt.timedelta(days=1): return payload([])
        return payload(row(day))
    with patch.dict(os.environ,{"KHOA_API_KEY":"test-only"}),patch.object(m,"get",fail_tomorrow):
        try: m.main();raise AssertionError("missing tomorrow accepted")
        except RuntimeError as ex: assert "today and tomorrow" in str(ex)
print("PASS: parser, date/range checks, duplicates, nested envelope, three-day collection, missing day and no key leak")

