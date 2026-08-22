# koganyyc01 / 2026-08-22 — consignor portal foundation
"""Patch existing DocType JSON. Run from repo root: python3 scripts/apply_json_patches.py"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(rel):
    p = ROOT / rel
    return json.loads(p.read_text()), p


def dump(p, data):
    p.write_text(json.dumps(data, indent=1) + "\n")
    print("patched", p)


def ensure_field(data, field, after=None):
    names = [f["fieldname"] for f in data["fields"]]
    if field["fieldname"] in names:
        return
    data["fields"].append(field)
    fo = data.get("field_order") or []
    if after and after in fo:
        i = fo.index(after) + 1
        fo.insert(i, field["fieldname"])
    elif field["fieldname"] not in fo:
        fo.append(field["fieldname"])
    data["field_order"] = fo


def ensure_role_perm(data, role, **flags):
    perms = data.setdefault("permissions", [])
    existing = next((p for p in perms if p.get("role") == role), None)
    if existing:
        existing.update(flags)
        return
    row = {
        "role": role,
        "read": 0,
        "write": 0,
        "create": 0,
        "delete": 0,
        "email": 1,
        "export": 0,
        "print": 1,
        "report": 0,
        "share": 0,
    }
    row.update(flags)
    perms.append(row)


sc, p = load("consignor/consignor/doctype/store_consignor/store_consignor.json")
ensure_field(
    sc,
    {
        "fieldname": "portal_user",
        "fieldtype": "Link",
        "label": "Portal User",
        "options": "User",
        "unique": 1,
        "description": "Website User with role Consignor. Set via Create Portal User.",
    },
    after="email",
)
ensure_role_perm(sc, "Consignor", read=1, write=1, create=0, delete=0, report=1)
dump(p, sc)

prod, p = load("consignor/consignor/doctype/consignor_product/consignor_product.json")
ensure_role_perm(prod, "Consignor", read=1, write=1, create=1, delete=0, report=1)
dump(p, prod)

do, p = load("consignor/consignor/doctype/consignor_dropoff/consignor_dropoff.json")
for f in do["fields"]:
    if f.get("fieldname") == "status":
        opts = f.get("options") or ""
        lines = [x for x in opts.replace("\\n", "\n").split("\n") if x]
        if "Accepted" not in lines:
            lines.append("Accepted")
        f["options"] = "\n".join(lines)
ensure_role_perm(do, "Consignor", read=1, write=1, create=1, delete=0, report=1)
dump(p, do)

sr, p = load("consignor/consignor/doctype/consignor_sales_report/consignor_sales_report.json")
ensure_role_perm(sr, "Consignor", read=1, write=0, create=0, delete=0, report=1)
dump(p, sr)

print("json patches complete")


prod, p = load("consignor/consignor/doctype/consignor_product/consignor_product.json")
# already loaded above in original script — reload to continue after first dump
prod, p = load("consignor/consignor/doctype/consignor_product/consignor_product.json")

def upsert_field(data, field, after=None):
    for i, f in enumerate(data["fields"]):
        if f.get("fieldname") == field["fieldname"]:
            f.update({k: v for k, v in field.items() if k != "fieldname"})
            return
    ensure_field(data, field, after=after)

# Main image + gallery + description + sale price + qty we hold
upsert_field(prod, {
    "fieldname": "product_image",
    "fieldtype": "Attach Image",
    "label": "Main Photo",
}, after="product_name")
upsert_field(prod, {
    "fieldname": "photos",
    "fieldtype": "Table",
    "label": "Photos",
    "options": "Consignor Product Photo",
}, after="product_image")
upsert_field(prod, {
    "fieldname": "description",
    "fieldtype": "Text Editor",
    "label": "Description",
}, after="photos")
upsert_field(prod, {
    "fieldname": "sale_price",
    "fieldtype": "Currency",
    "label": "Sale Price",
    "in_list_view": 1,
}, after="description")
# keep retail_price in sync conceptually; sale_price is the portal field
upsert_field(prod, {
    "fieldname": "qty_on_hand",
    "fieldtype": "Int",
    "label": "Stock We Are Holding",
    "read_only": 1,
    "description": "Qty the store is holding. Staff or later HDM-Sales.ps1 updates this; not a live POS feed.",
}, after="sale_price")

# If quantity_in_stock exists, leave it; qty_on_hand is the portal-facing field
ensure_role_perm(prod, "Consignor", read=1, write=1, create=1, delete=0, report=1)
dump(p, prod)
print("product fields patched")
