# Entries of this app in the shared menu of Retail Store (retail_store/menu.py)
import frappe

from retail_consignor_management.permissions import get_store_consignor_for_user, is_consignor, is_staff
from retail_consignor_management.portal import get_portal_rights


def labels_app_installed():
	"""True when Retail Labels is on the site, so /label-creator is a real page."""
	return "retail_labels" in (frappe.get_installed_apps() or [])


def get_menu_items():
	"""Hook: retail_menu_items. What the logged-in person can open in the consignor portal."""
	staff = is_staff()
	if not staff and not (is_consignor() and get_store_consignor_for_user()):
		return []

	rights = get_portal_rights()
	entries = [
		("Consignor Portal" if staff else "Home", "/consignor/home", True),
		("Consignor Applicants", "/consignor-applicants", rights["can_see_applicants"]),
		("Details", "/consignor-details", True),
		("Products", "/consignor-products", True),
		("Print labels", "/label-creator", labels_app_installed()),
		("New product", "/consignor-products-create", rights["can_create_product"]),
		("Consignor Stock Drop-offs", "/consignor-dropoff", True),
		("Consignor Stock Returns", "/consignor-return", True),
		("Transfer stock", "/consignor-transfer", rights["can_transfer"]),
		("Adjustments", "/consignor-adjustments", rights["can_adjust"]),
		("Ledger", "/consignor-ledger", rights["can_see_ledger"]),
		("Payouts", "/consignor-payout", rights["can_see_ledger"]),
		("Rent and fees", "/consignor-fees", rights["can_see_ledger"]),
		("Sales", "/consignor-sales", rights["can_see_sales"]),
		("Monthly reports", "/consignor-monthly-report", True),
		("Send reports", "/consignor-send-reports", rights["can_send_reports"]),
	]
	also = {
		"/consignor/home": ["/consignor-home"],
		"/consignor-products": ["/consignor-products-edit"],
		"/consignor-sales": ["/consignor-product-sales"],
		"/consignor-monthly-report": ["/consignor-monthly-report-detail"],
	}
	# A consignor doesn't need the "Consignment" group; staff keep it.
	return [
		{
			"section": "Consignment" if staff else "",
			"title": title,
			"route": route,
			"hint": "Consignors, their products, stock and sales" if route == "/consignor/home" else None,
			"also": also.get(route, []),
		}
		for title, route, allowed in entries
		if allowed
	]
