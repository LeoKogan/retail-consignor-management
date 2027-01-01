# Portal dashboard with real-time stats, charts, and account summary
import frappe
from frappe.utils import flt, getdate, add_months, today, get_first_day, get_last_day
from retail_consignor_management.menu import labels_app_installed
from retail_consignor_management.outlets import apply_warehouse_stock
from retail_consignor_management.portal import require_consignor_user, apply_portal_context
from retail_consignor_management.statuses import effective_status, get_status_display


def can_print_labels(consignor, terminated=False):
    """Active consignors can open Label Creator when that app is installed."""
    return bool(consignor) and not terminated and labels_app_installed()


def get_context(context):
    # Handle access denied gracefully instead of HTTP 500
    try:
        consignor = require_consignor_user()
    except frappe.PermissionError as e:
        context.no_cache = 1
        context.retail_menu_page = True
        context.access_denied = True
        context.access_message = str(e)
        return

    apply_portal_context(context, consignor)
    context.can_print_labels = False

    if not consignor:
        context.product_count = 0
        context.dropoff_count = 0
        context.return_count = 0
        context.ledger_count = 0
        return

    filters = {"email_id": consignor}
    drop_filters = {"consignor": consignor}

    # Basic counts
    context.product_count = frappe.db.count("Consignor Product", {**filters, "variant_of": ["is", "not set"]})
    context.dropoff_count = frappe.db.count("Consignor Dropoff", drop_filters)
    # The same returns the Returns page lists: made in the portal or directly in Desk.
    context.return_count = frappe.db.count("Consignor Return", drop_filters) + frappe.db.count(
        "Consignor Adjustment", {**drop_filters, "consignor_return": ["is", "not set"]}
    )
    context.ledger_count = frappe.db.count("Consignor Ledger Entry", drop_filters) if frappe.db.exists("DocType", "Consignor Ledger Entry") else 0

    # Account summary
    consignor_doc = frappe.get_doc("Store Consignor", consignor)
    # Greet the person by first name; the other pages keep showing the brand.
    context.consignor_greeting = (consignor_doc.get("first_name") or "").strip() or context.consignor_label
    context.consignor_status = effective_status(consignor_doc)
    context.is_terminated = context.consignor_status == "Terminated"
    context.consignor_status_display = get_status_display(consignor_doc)
    context.can_print_labels = can_print_labels(consignor, context.is_terminated)
    if context.is_terminated:
        context.account_balance = flt(consignor_doc.account_balance)
        context.store_credit = flt(consignor_doc.store_credit)
        return
    context.account_balance = flt(consignor_doc.account_balance)
    context.store_credit = flt(consignor_doc.store_credit)
    context.consignor_rate = flt(consignor_doc.consignor_rate)

    # Inventory summary
    products = frappe.get_all(
        "Consignor Product",
        filters={"email_id": consignor, "approval_status": "Approved", "has_variants": 0},
        fields=["name", "item", "product_sell_price", "original_price", "expiry_status", "qty_on_hand"],
    )
    products = apply_warehouse_stock(products)
    context.total_inventory_value = sum(flt(p.product_sell_price) * flt(p.qty_on_hand) for p in products)
    context.active_products = len([p for p in products if p.expiry_status in ["Active", "Expiring Soon", None]])
    context.expiring_soon = len([p for p in products if p.expiry_status == "Expiring Soon"])
    context.pending_discounts = frappe.db.count("Consignor Product", {**filters, "discount_request": [">", 0]})
    context.pending_approval = frappe.db.count("Consignor Product", {
        "email_id": consignor,
        "approval_status": "Pending Manager Approval"
    })

    # Sales summary - this month
    this_month_start = get_first_day(today())
    this_month_end = get_last_day(today())

    # Get sales from ledger entries
    sales_this_month = frappe.get_all(
        "Consignor Ledger Entry",
        filters={
            "consignor": consignor,
            "entry_type": ["in", ["Sale", "Sale Return", "POS Sale", "Sales Invoice"]],
            "posting_date": ["between", [this_month_start, this_month_end]],
        },
        fields=["amount"],
    )
    context.sales_this_month = sum(flt(s.amount) for s in sales_this_month)

    # Last month comparison
    last_month_start = get_first_day(add_months(today(), -1))
    last_month_end = get_last_day(add_months(today(), -1))
    sales_last_month = frappe.get_all(
        "Consignor Ledger Entry",
        filters={
            "consignor": consignor,
            "entry_type": ["in", ["Sale", "Sale Return", "POS Sale", "Sales Invoice"]],
            "posting_date": ["between", [last_month_start, last_month_end]],
        },
        fields=["amount"],
    )
    context.sales_last_month = sum(flt(s.amount) for s in sales_last_month)

    # Sales trend (last 6 months for chart)
    context.sales_trend = get_sales_trend(consignor, 6)
    context.sales_chart = {
        "labels": [f"{m['month']} {m['year']}" for m in context.sales_trend],
        "datasets": [{"values": [m["total"] for m in context.sales_trend]}],
    }

    # Recent activity
    context.recent_sales = frappe.get_all(
        "Consignor Ledger Entry",
        filters={
            "consignor": consignor,
            "entry_type": ["in", ["Sale", "Sale Return", "POS Sale", "Sales Invoice"]],
        },
        fields=["posting_date", "remarks", "amount", "reference_doctype", "reference_name"],
        order_by="posting_date desc, creation desc",
        limit=5,
    )
    for sale in context.recent_sales:
        sale.product_label = get_recent_sale_label(sale)

    # Pending payouts
    context.pending_payouts = frappe.db.count("Consignor Payout", {
        "consignor": consignor,
        "status": "Pending",
    })

    # Check settings for minimum payout
    settings = frappe.get_single("Consignor Settings")
    context.minimum_payout = flt(settings.minimum_payout_amount)
    context.can_request_payout = context.account_balance >= context.minimum_payout
    context.store_credit_enabled = settings.enable_store_credit


def get_recent_sale_label(sale):
	"""Product name for a recent sale, with the SKU when both are known."""
	name = sku = None
	if sale.reference_doctype == "Consignor Product Sale" and sale.reference_name:
		row = frappe.db.get_value(
			"Consignor Product Sale", sale.reference_name, ["product_name", "sku"], as_dict=True
		)
		if row:
			name, sku = row.product_name, row.sku
	if not name and sale.remarks:
		# Ledger remarks for a till sale are "Sale of SKU x qty".
		parts = (sale.remarks or "").replace("Sale return of ", "Sale of ").split()
		if len(parts) >= 3 and parts[0] == "Sale" and parts[1] == "of":
			sku = sku or parts[2]
	if sku and not name:
		name = frappe.db.get_value("Consignor Product", sku, "product_name") or frappe.db.get_value(
			"Item", sku, "item_name"
		)
	if name and sku and name != sku:
		return f"{name} ({sku})"
	return name or sku or sale.remarks or "Sale"


def get_sales_trend(consignor, months):
    """Get monthly sales totals for chart."""
    trend = []
    for i in range(months - 1, -1, -1):
        month_date = add_months(today(), -i)
        month_start = get_first_day(month_date)
        month_end = get_last_day(month_date)

        sales = frappe.get_all(
            "Consignor Ledger Entry",
            filters={
                "consignor": consignor,
                "entry_type": ["in", ["Sale", "Sale Return", "POS Sale", "Sales Invoice"]],
                "posting_date": ["between", [month_start, month_end]],
            },
            fields=["amount"],
        )
        total = sum(flt(s.amount) for s in sales)

        trend.append({
            "month": getdate(month_start).strftime("%b"),
            "year": getdate(month_start).strftime("%Y"),
            "total": total,
        })

    return trend
