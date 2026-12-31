import frappe
from frappe import _
from frappe.model.document import Document


class ConsignorSettings(Document):
	def validate(self):
		from retail_consignor_management.rent import validate_rent_settings
		from retail_consignor_management.report_emails import validate_settings

		validate_rent_settings(self)
		validate_settings(self)
		from retail_consignor_management.retail_consignor_management.doctype.consignor_applicant.consignor_applicant import (
			parse_notification_emails,
		)
		from retail_consignor_management.validation import EMAIL_RE

		emails = parse_notification_emails(self.get("applicant_notification_email"))
		for email in emails:
			if not EMAIL_RE.fullmatch(email):
				frappe.throw(_("Applicant Notification Email '{0}' is not a valid email address.").format(email))
		if self.get("applicant_notification_email"):
			self.applicant_notification_email = ", ".join(emails)

		from retail_consignor_management.terms import check_settings

		check_settings(self)

		company = self.company
		if not company:
			from retail_consignor_management.consignment_dropoff import get_company

			# Resolve without the saved settings value when the form clears it.
			company = frappe.conf.get("consignor_company") or frappe.db.get_single_value(
				"Global Defaults", "default_company"
			)
			if not company:
				companies = frappe.get_all("Company", pluck="name", limit_page_length=2)
				if len(companies) == 1:
					company = companies[0]

		warehouses = [r.warehouse for r in (self.allowed_warehouses or [])]
		if self.default_warehouse:
			warehouses.append(self.default_warehouse)

		if (warehouses or self.clearing_account or self.enable_stock_posting) and not company:
			frappe.throw(_("Select a Company in Consignor Settings."))

		for wh in warehouses:
			row = frappe.db.get_value("Warehouse", wh, ["company", "is_group", "disabled"], as_dict=True)
			if not row or row.company != company or row.is_group or row.disabled:
				frappe.throw(
					_("Warehouse {0} must be an enabled, non-group warehouse of company {1}.").format(wh, company)
				)

		allowed = [r.warehouse for r in (self.allowed_warehouses or [])]
		if self.outlet_warehouse_group:
			from retail_consignor_management.consignment_dropoff import get_group_warehouses

			group = frappe.db.get_value(
				"Warehouse", self.outlet_warehouse_group, ["company", "is_group", "disabled"], as_dict=True
			)
			if not group or group.company != company or not group.is_group or group.disabled:
				frappe.throw(_("The outlet group must be an enabled group warehouse of company {0}.").format(company))
			allowed = get_group_warehouses(self.outlet_warehouse_group)
			if not allowed:
				frappe.throw(_("The group {0} has no warehouses yet. Add the outlets to it first.").format(self.outlet_warehouse_group))
		if self.default_warehouse and allowed and self.default_warehouse not in allowed:
			frappe.throw(_("The default outlet must be one of the outlets."))

		if self.clearing_account:
			acc = frappe.db.get_value(
				"Account",
				self.clearing_account,
				["company", "is_group", "root_type", "disabled"],
				as_dict=True,
			)
			if not acc or acc.company != company or acc.is_group or acc.disabled or acc.root_type != "Liability":
				frappe.throw(
					_("The clearing account must be an enabled liability ledger account of company {0}.").format(company)
				)

		if self.record_in_accounts:
			from retail_consignor_management.accounting import validate_accounts

			validate_accounts(self, company)

	def on_update(self):
		branding_fields = (
			"site_brand_name", "brand_short_name", "brand_website_url", "store_locations_heading",
			"company", "legal_entity_name",
		)
		before = self.get_doc_before_save()
		changed = any(self.has_value_changed(name) for name in branding_fields)
		if before:
			def location_values(doc):
				return [
					(row.get("location_name"), row.get("location_code"), row.get("address"),
					 row.get("location_address"), row.get("footer_order"))
					for row in (doc.get("store_locations") or [])
				]
			changed = changed or location_values(before) != location_values(self)
		if changed:
			from retail_consignor_management.welcome import brand_email_footer, brand_website_name

			brand_website_name()
			brand_email_footer()
		if self.charge_rent and self.has_value_changed("charge_rent"):
			from retail_consignor_management.rent import start_charging

			start_charging(self)
		if self.enable_stock_posting:
			from retail_consignor_management.consignment_dropoff import ensure_clearing_account, get_company

			ensure_clearing_account(get_company())
