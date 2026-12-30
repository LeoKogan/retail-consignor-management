# koganyyc01 portal-experience-v1
import frappe
from frappe.utils import cint, flt
from retail_consignor_management.portal import require_consignor_user, apply_portal_context
from retail_consignor_management.consignment_dropoff import get_consignor_rate
from retail_consignor_management.outlets import add_held_together, add_holdings, apply_warehouse_stock, describe
from retail_consignor_management.variants import get_option_list, get_options
from retail_consignor_management.permissions import is_staff


PAGE_LENGTH = 100


def get_context(context):
    consignor = require_consignor_user()
    apply_portal_context(context, consignor)
    name = frappe.form_dict.get("name")
    context.view = None
    context.photos = []
    if name:
        doc = frappe.get_doc("Consignor Product", name)
        if not is_staff() and doc.email_id != consignor:
            frappe.throw("Not permitted", frappe.PermissionError)
        context.view = doc
        context.rate = get_consignor_rate(doc)
        context.overall_rate = get_consignor_rate(frappe._dict(email_id=doc.email_id, variant_of=doc.variant_of))
        listed = {o["name"].lower(): o["values"] for o in get_option_list()}
        context.options = [{"name": name, "values": listed.get(name.lower(), [])} for name in get_options(doc)]
        context.variants = get_variant_rows(doc.name) if doc.has_variants else []
        parts = context.variants or apply_warehouse_stock(
            add_holdings([frappe._dict(name=doc.name, item=doc.item, qty_on_hand=doc.qty_on_hand)])
        )
        context.holding = sum(flt(p.qty_on_hand) for p in parts)
        context.outlet_lines = describe(hold_together(parts), context.holding)
        context.main_name = doc.variant_of and frappe.db.get_value("Consignor Product", doc.variant_of, "product_name")
        context.full_price = flt(doc.original_price) or flt(doc.product_sell_price) or flt(doc.sale_price)
        context.can_discount = context.is_manager or not context.is_staff
        photos = []
        seen = set()
        if doc.product_image:
            photos.append({"image": doc.product_image, "caption": "Main", "is_main": True})
            seen.add(doc.product_image)
        for row in doc.get("photos") or []:
            url = row.image
            if not url or url in seen:
                continue
            photos.append({"image": url, "caption": row.caption or "", "is_main": False})
            seen.add(url)
        if not photos and doc.variant_of:
            image = frappe.db.get_value("Consignor Product", doc.variant_of, "product_image")
            photos = [{"image": image, "caption": "Main", "is_main": True}] if image else []
        context.photos = photos
    else:
        context.option_list = get_option_list()
        # Variants are listed on the page of their main product.
        filters = {"email_id": consignor, "variant_of": ["is", "not set"]}
        context.search_text = (frappe.form_dict.get("search") or "").strip()
        matching = find_products(consignor, context.search_text) if consignor and context.search_text else None
        if matching is not None:
            filters["name"] = ["in", matching or [""]]
        context.total = frappe.db.count("Consignor Product", filters) if consignor else 0
        context.page_count = max(1, -(-context.total // PAGE_LENGTH))
        context.page_no = min(max(1, cint(frappe.form_dict.get("page"))), context.page_count)
        context.products = (
            frappe.get_all(
                "Consignor Product",
                filters=filters,
                fields=[
                    "name",
                    "email_id",
                    "consignor_rate",
                    "product_name",
                    "product_sku",
                    "sale_price",
                    "product_sell_price",
                    "original_price",
                    "discount_percent",
                    "discount_request",
                    "has_variants",
                    "item",
                    "qty_on_hand",
                    "quantity_in_stock",
                    "approval_status",
                    "can_be_sold_online",
                    "online_url",
                    "product_image",
                    "modified",
                ],
                order_by="modified desc, name asc",
                limit_start=(context.page_no - 1) * PAGE_LENGTH,
                limit_page_length=PAGE_LENGTH,
            )
            if consignor
            else []
        )
        for product in context.products:
            product.rate = get_consignor_rate(product)
            if product.has_variants:
                product.update(summarise_variants(get_variant_rows(product.name)))
        plain = apply_warehouse_stock(add_holdings([p for p in context.products if not p.has_variants]))
        for product in plain:
            product.outlet_lines = describe(product.held, product.qty_on_hand)


def find_products(consignor, search):
    """Products, or main products of variants, with the text in their name or SKU."""
    text = "%" + search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    rows = frappe.get_all(
        "Consignor Product",
        filters={"email_id": consignor},
        or_filters={"product_name": ["like", text], "product_sku": ["like", text]},
        fields=["name", "variant_of"],
        limit_page_length=0,
    )
    return list({row.variant_of or row.name for row in rows})


def get_variant_rows(product):
    rows = frappe.get_all(
        "Consignor Product",
        filters={"variant_of": product},
        fields=["name", "email_id", "variant_of", "item", "consignor_rate", "product_sku", "product_sell_price", "original_price",
                "discount_percent", "discount_request", "qty_on_hand", "approval_status"],
        order_by="creation asc, name asc",
        limit_page_length=0,
    )
    for row in apply_warehouse_stock(add_holdings(rows)):
        row.outlet_lines = describe(row.held, row.qty_on_hand)
        row.rate = get_consignor_rate(row)
        row.options = " / ".join(
            frappe.get_all(
                "Consignor Product Option",
                filters={"parent": row.name, "parenttype": "Consignor Product"},
                order_by="idx asc",
                pluck="option_value",
            )
        )
    return rows


def hold_together(rows):
    held = {}
    for row in rows:
        add_held_together(held, row.held)
    return held


def summarise_variants(rows):
    """What the product list shows for a product with variants."""
    prices, rates = [flt(r.product_sell_price) for r in rows], [flt(r.rate) for r in rows]
    summary = {
        "variant_count": len(rows),
        "variants_waiting": len([r for r in rows if r.approval_status == "Pending Manager Approval"]),
        "qty_on_hand": sum(flt(r.qty_on_hand) for r in rows),
        "needs_count": any(flt(r.qty_on_hand) < 0 for r in rows),
        "discount_request": max([flt(r.discount_request) for r in rows], default=0),
    }
    summary["outlet_lines"] = describe(hold_together(rows), summary["qty_on_hand"])
    if rows:
        summary.update(lowest=min(prices), highest=max(prices), lowest_rate=min(rates), highest_rate=max(rates))
    return summary
