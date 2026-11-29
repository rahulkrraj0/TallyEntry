#!/usr/bin/env python3
"""Check the read requests of the new TallyEntry endpoints against a REAL Tally. Standard library only; read-only (exports only).

    python verify_real_tally.py --company "Your Company Name" [--url http://localhost:9000] [--from 20260401 --to 20261130]

For every request it prints what Tally answered and saves the raw reply under ./responses/. Send me the ./responses folder
(or the printed summary) and I will check the parsers against what your Tally really returns.
Nothing is written to Tally: every request is an Export.
"""
import argparse, os, re, sys, urllib.request
from xml.sax.saxutils import escape

HERE = os.path.dirname(os.path.abspath(__file__))


def decode(raw: bytes) -> str:
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("utf-16", errors="replace")


def post(url: str, body: str) -> str:
    req = urllib.request.Request(url, data=body.encode("utf-8"), headers={"Content-Type": "text/xml; charset=utf-8"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return decode(r.read())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:9000")
    ap.add_argument("--company", required=True, help="Company name exactly as shown in Tally (it must be open)")
    ap.add_argument("--from", dest="start", default="20260401", help="yyyymmdd")
    ap.add_argument("--to", dest="end", default="20261130", help="yyyymmdd")
    a = ap.parse_args()
    out = os.path.join(HERE, "responses")
    os.makedirs(out, exist_ok=True)
    bad = 0
    for name in sorted(os.listdir(os.path.join(HERE, "requests"))):
        body = open(os.path.join(HERE, "requests", name), encoding="utf-8").read()
        body = body.replace("{COMPANY}", escape(a.company)).replace("{FROM}", a.start).replace("{TO}", a.end)
        label = name[:-4]
        try:
            reply = post(a.url, body)
        except Exception as e:  # noqa: BLE001
            print(f"[FAIL] {label}: {e}")
            bad += 1
            continue
        open(os.path.join(out, name), "w", encoding="utf-8").write(reply)
        errors = re.findall(r"<LINEERROR>(.*?)</LINEERROR>|<DESC>(.*?)</DESC>", reply, re.S)
        elements = re.findall(r"<(LEDGER|GROUP|STOCKITEM|STOCKGROUP|UNIT|GODOWN|COSTCENTRE|COSTCATEGORY|VOUCHERTYPE|VOUCHER)[ >]", reply)
        has_collection = "<COLLECTION" in reply
        status = "OK  " if has_collection and not re.search(r"<LINEERROR>|Unknown Request|could not|not found", reply, re.I) else "CHECK"
        if status != "OK  ":
            bad += 1
        print(f"[{status}] {label}: {len(reply):>7} bytes, {len(elements):>4} record(s)" + ("" if has_collection else "  <- no <COLLECTION> in reply"))
        if status != "OK  ":
            print("        first 300 chars:", reply[:300].replace("\n", " "))
        elif elements:
            m = re.search(r"<(LEDGER|GROUP|STOCKITEM|STOCKGROUP|UNIT|GODOWN|COSTCENTRE|COSTCATEGORY|VOUCHERTYPE|VOUCHER)[ >].*?</\1>", reply, re.S)
            if m:
                print("        first record:", re.sub(r"\s+", " ", m.group(0))[:400])
    print(f"\nSaved raw replies in {out}")
    print("ALL REQUESTS ANSWERED" if not bad else f"{bad} request(s) need a look - send me the responses folder")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
