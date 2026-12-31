# Copyright (c) 2026, Nardo and contributors
# For license information, please see license.txt

import frappe
from frappe.utils import now_datetime

# role -> desk access
ROLES = {
	"Consignor": 0,
	"Consignor User": 0,
	"Consignor Manager": 1,
	"Store Associate": 1,
	"Store Manager": 1,
	"Sales Store Manager": 1,
	"Sales Associate": 1,
}


def ensure_roles():
	"""Create missing roles before DocTypes are synced, and keep consignors out of Desk.

	Frappe makes anyone with a Desk role a System User, so one ticked box on a
	consignor role would open Desk to every consignor. Other roles are left as they are.
	"""
	for role, desk_access in ROLES.items():
		if not frappe.db.exists("Role", role):
			frappe.get_doc(
				{"doctype": "Role", "role_name": role, "desk_access": desk_access}
			).insert(ignore_permissions=True)
		elif not desk_access and frappe.db.get_value("Role", role, "desk_access"):
			doc = frappe.get_doc("Role", role)
			doc.desk_access = 0
			doc.save(ignore_permissions=True)  # also updates the users who have it


def ensure_consignor_role():
	ensure_roles()


def before_install():
	ensure_roles()


def before_migrate():
	check_retail_store()
	ensure_roles()
	allow_overdue_updates()


# Files of this app that Frappe only imports when the site's record is older: DocType -> its "standard" field.
STANDARD_RECORDS = {"Web Form": ("is_standard", 1), "Print Format": ("standard", "Yes"), "Report": ("is_standard", "Yes"), "Number Card": ("is_standard", 1), "Dashboard Chart": ("is_standard", 1)}


def allow_overdue_updates():
	"""Let a migrate update this app's records whose modified time is still in the future.

	On a new site that time is written before the setup wizard sets the time zone, so it can be hours
	ahead. Until then Frappe takes the record for newer than the file and skips the update silently.
	"""
	for doctype, (field, value) in STANDARD_RECORDS.items():
		for name in frappe.get_all(
			doctype,
			filters={"module": "Retail Consignor Management", field: value, "modified": [">", now_datetime()]},
			pluck="name",
		):
			frappe.db.set_value(doctype, name, "modified", "2000-01-01 00:00:00", update_modified=False)


def check_retail_store():
	"""Frappe installs required apps only with a new install, so an older site can lack Retail Store."""
	if "retail_store" not in frappe.get_installed_apps():
		frappe.throw(
			"Retail Consignor Management now needs the Retail Store app. Back up the site, install hrms "
			"and retail_store on it, then run migrate again. Nothing was changed by this app."
		)


def after_install():
	ensure_roles()


def after_sync():
	"""Runs after fixtures are imported on a fresh install."""
	ensure_roles()
	from retail_consignor_management.statuses import migrate_statuses

	# Fresh installs skip patches; migrations also fill links missing after direct imports.
	migrate_statuses()
	from retail_consignor_management.consignment_dropoff import install_consignment_setup
	from retail_consignor_management.rent import set_starting_values

	install_consignment_setup()
	set_starting_values()
	from retail_consignor_management.terms import add_starting_text

	add_starting_text()
	from retail_consignor_management.welcome import brand_email_footer, brand_website_name

	brand_website_name()
	brand_email_footer()
	if not frappe.db.get_single_value("Consignor Settings", "legal_entity_name"):
		frappe.db.set_single_value(
			"Consignor Settings", "legal_entity_name", "2624691 ALBERTA LTD.", update_modified=False
		)
	if not (frappe.db.get_single_value("Consignor Settings", "applicant_notification_email") or "").strip():
		frappe.db.set_single_value(
			"Consignor Settings",
			"applicant_notification_email",
			"shop@craftedgoods.ca",
			update_modified=False,
		)
	sync_sidebar()


def after_migrate():
	after_sync()


def sync_sidebar():
	from retail_consignor_management.sidebar import sync_consignor_sidebar_sections

	sync_consignor_sidebar_sections()


def on_company_created(doc, method=None):
	"""Create the clearing account when the company is created after app installation."""
	from retail_consignor_management.consignment_dropoff import ensure_clearing_account, get_company

	company = get_company(required=False)
	if company and company == doc.name:
		ensure_clearing_account(company, required=False)
