import json, urllib.request
URL = "https://www.icehq.com.au/purchase-page/stick-and-puck?format=json"
req = urllib.request.Request(URL, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36", "Accept": "application/json"})
with urllib.request.urlopen(req, timeout=20) as r:
    print("STATUS", r.status, r.headers.get("Content-Type"))
    d = json.loads(r.read())
print("top keys:", list(d))
item = d.get("item") or {}
print("item keys:", list(item))
for k in ("title", "id", "fullUrl", "productType", "structuredContent"):
    v = item.get(k)
    print(f"--- {k}:", json.dumps(v, indent=1)[:1500] if not isinstance(v, str) else v)
sc = item.get("structuredContent") or {}
for v in (sc.get("variants") or item.get("variants") or []):
    print(json.dumps(v)[:600])
print("variantOptionOrdering:", sc.get("variantOptionOrdering"))
