# koganyyc01 portal-experience-v1 — multi-product dropoff orders
import frappe
from frappe.utils import flt
from retail_consignor_management import portal_lists as lists
from retail_consignor_management import portal_stock_lists as stock_lists
from retail_consignor_management.portal import require_consignor_user, apply_portal_context
from retail_consignor_management.outlets import add_outlets


def dropoff_day(d):
    """The date shown on the page: delivery date, or the drop-off date for older documents."""
    return d.delivery_date or (str(d.dropoff_date)[:10] if d.dropoff_date else None)


def dropoff_order(d):
    return (str(d.delivery_date or ""), str(d.dropoff_date or ""), str(d.modified or ""))


def get_context(context):
    consignor = require_consignor_user()
    apply_portal_context(context, consignor)
    context.title = "Consignor Stock Drop-offs"
    context.dropoffs = []
    context.approved_products = []
    context.approved_products_json = "[]"
    context.detail_mode = False
    exporting = lists.is_export(context)
    context.focus_name = "" if exporting else (frappe.form_dict.get("name") or "").strip()

    if not consignor:
        return
    if not exporting:
        add_outlets(context)

    filters = {"consignor": consignor}
    if context.focus_name:
        filters["name"] = context.focus_name
        context.detail_mode = True

    context.dropoffs = frappe.get_all(
        "Consignor Dropoff",
        filters=filters,
        fields=["name", "docstatus", "dropoff_date", "delivery_date", "status", "total_items", "estimated_value", "notes", "modified", "custom_target_warehouse"],
        order_by="delivery_date desc, dropoff_date desc, modified desc",
        limit_page_length=1 if context.detail_mode else 0,
    )
    context.dropoffs = sorted(context.dropoffs, key=dropoff_order, reverse=True)
    lines = stock_lists.child_lines(
        "Consignor Dropoff Item", context.dropoffs, "Consignor Dropoff",
        ["product", "item_description", "quantity", "estimated_value", "condition"],
    )
    products = stock_lists.products(
        consignor, [it.get("product") for rows in lines.values() for it in rows]
    )
    label = stock_lists.outlet_labels()
    for d in context.dropoffs:
        d["outlet"] = label(d.custom_target_warehouse)
        d["line_items"] = lines[d.name]
        for it in d["line_items"]:
            retail = None
            prod = products.get(it.get("product"))
            if prod:
                it["product_name"] = prod.product_name or it.get("product_name")
                it["product_sku"] = prod.product_sku
                retail = prod.product_sell_price
                if retail is None:
                    retail = prod.sale_price
            it["retail_price"] = flt(retail) if retail is not None else None
            it["qty"] = it.get("quantity")

    if not context.detail_mode:
        context.dropoffs = stock_lists.apply(
            context, context.dropoffs, path="/consignor-dropoff", kind="dropoffs", consignor=consignor,
            date=dropoff_day,
            outlet=lambda d: d.get("custom_target_warehouse"),
            lines=lambda d: d.line_items,
            extra_label="Retail price",
            extra=lambda d, line: line.get("retail_price"),
            date_sort=lambda d: (str(dropoff_day(d))[:10], *dropoff_order(d)[1:]),
        )

    if not context.detail_mode and not exporting:
        context.approved_products = frappe.get_all(
            "Consignor Product",
            filters={"email_id": consignor, "approval_status": "Approved", "has_variants": 0},
            fields=["name", "product_name", "product_sku", "sale_price", "product_sell_price"],
            order_by="product_name asc",
            limit_page_length=0,
        )
        context.approved_products_json = frappe.as_json(context.approved_products).replace("<", "\\u003c")
