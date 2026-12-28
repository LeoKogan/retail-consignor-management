# koganyyc01 portal-experience-v1 — multi-product return orders
import frappe
from frappe.utils import strip_html
from retail_consignor_management.portal import require_consignor_user, apply_portal_context


def get_context(context):
    consignor = require_consignor_user()
    apply_portal_context(context, consignor)
    context.returns = []
    context.products = []
    context.products_json = "[]"
    context.detail_mode = False
    context.focus_name = (frappe.form_dict.get("name") or "").strip()

    if not consignor:
        return

    context.detail_mode = bool(context.focus_name)
    context.returns = get_returns(consignor, context.focus_name)

    if not context.detail_mode:
        context.products = frappe.get_all(
            "Consignor Product",
            filters={"email_id": consignor, "has_variants": 0},
            fields=["name", "product_name", "product_sku", "qty_on_hand"],
            order_by="product_name asc",
            limit_page_length=0,
        )
        context.products_json = frappe.as_json(context.products).replace("<", "\\u003c")


def get_returns(consignor, name=None):
    """Returns made here (Consignor Return) and those made directly in Desk (Consignor Adjustment)."""
    if name:
        # Approving a return creates an adjustment. Show the return it came from.
        name = (
            frappe.db.get_value("Consignor Adjustment", {"name": name, "consignor": consignor}, "consignor_return")
            or name
        )
    filters = {"consignor": consignor, **({"name": name} if name else {})}
    returns = frappe.get_all(
        "Consignor Return",
        filters=filters,
        fields=["name", "return_date", "status", "remarks", "modified"],
        order_by="modified desc",
        limit_page_length=100,
    )
    for r in returns:
        r["line_items"] = frappe.get_all(
            "Consignor Return Item",
            filters={"parent": r.name},
            fields=["product", "product_name", "qty", "reason"],
        )

    adjustments = frappe.get_all(
        "Consignor Adjustment",
        filters={**filters, "consignor_return": ["is", "not set"]},
        fields=["name", "date", "status", "comments", "modified"],
        order_by="modified desc",
        limit_page_length=100,
    )
    for r in adjustments:
        r["return_date"] = r.date
        r["remarks"] = strip_html(r.comments or "").strip()
        r["line_items"] = frappe.get_all(
            "Consignor Dropoff Products",
            filters={"parent": r.name, "parenttype": "Consignor Adjustment"},
            fields=["product_name", "quantity"],
            order_by="idx asc",
        )
        for line in r["line_items"]:
            line["product"], line["qty"] = line["product_name"], line["quantity"]  # links to the product
            line["product_name"] = frappe.db.get_value("Consignor Product", line["product"], "product_name")
    return sorted(returns + adjustments, key=lambda r: str(r.modified), reverse=True)[:100]
