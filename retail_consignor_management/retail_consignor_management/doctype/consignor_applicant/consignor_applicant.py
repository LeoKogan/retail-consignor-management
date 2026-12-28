# Copyright (c) 2025, Nardo and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import today

from retail_consignor_management.validation import validate_document


def has_outgoing_email():
	if frappe.db.exists("Email Account", {"enable_outgoing": 1}):
		return True
	return bool(frappe.conf.get("mail_server"))


class ConsignorApplicant(Document):
	def validate(self):
		"""Validate all fields and show all errors at once."""
		validate_document(self)
		# Notification conditions are restricted expressions, so store the result in a field.
		self.notification_email_available = 1 if has_outgoing_email() else 0

	def on_update(self):
		"""Handle status changes: send contract or create consignor."""
		if self.has_value_changed("application_status"):
			if self.application_status == "Contract Sent":
				self.send_contract_email()
			elif self.application_status in ("Accepted", "Contract Signed"):
				self.create_consignor()

	def send_contract_email(self):
		"""Send the contract when the status changes to Contract Sent."""
		if not has_outgoing_email():
			frappe.msgprint(
				_("Contract email was not sent. Configure a default outgoing Email Account, then send the contract.")
			)
			return

		context = {"first_name": self.first_name, "doc": self}
		if frappe.db.exists("Email Template", "Contract to New Consignor"):
			template = frappe.get_doc("Email Template", "Contract to New Consignor")
			source = template.response_html if template.use_html else template.response
			email_content = frappe.render_template(source, context)
		else:
			email_content = frappe.render_template(
				"<p>Hello {{ first_name }},</p><p>Your consignment contract is ready for review. "
				"Please contact us if you have any questions.</p>",
				context,
			)

		today_date = today()
		subject = f"{today_date} {self.brand_name} Contract for Review"
		attachments = []
		if frappe.db.exists("Print Format", "Consignor Applicant Contract"):
			try:
				pdf_output = frappe.get_print(
					doctype="Consignor Applicant",
					name=self.name,
					print_format="Consignor Applicant Contract",
					as_pdf=True,
					no_letterhead=0,
				)
			except Exception:
				frappe.log_error(
					message=frappe.get_traceback(),
					title="Send Contract Email Failed",
				)
				frappe.msgprint(_("Failed to generate contract PDF. Check the print format."))
				return
			attachments.append(
				{"fname": f"{today_date}_{self.brand_name}_Contract.pdf", "fcontent": pdf_output}
			)

		frappe.sendmail(
			recipients=[self.email_id],
			subject=subject,
			message=email_content,
			attachments=attachments,
			reference_doctype=self.doctype,
			reference_name=self.name,
		)
		frappe.msgprint(_("Contract email queued for {0}").format(self.email_id))

	def create_consignor(self):
		"""Create Brand, Store Consignor, and portal User when an application is accepted."""
		existing = frappe.db.get_value("Store Consignor", {"email_id": self.email_id}, "name")
		if existing:
			self.db_set("consignor_id", existing, update_modified=False)
			frappe.msgprint(_("Store Consignor with email {0} already exists.").format(self.email_id))
			return existing

		if not frappe.db.exists("Brand", self.brand_name):
			frappe.get_doc(
				{
					"doctype": "Brand",
					"brand": self.brand_name,
					"description": self.brand_description,
				}
			).insert(ignore_permissions=True)

		names = (self.brand_name or "").split()
		prefix = "".join(name[:1].upper() for name in names if name)

		values = {
			"doctype": "Store Consignor",
			"prefix": prefix,
			"enabled": 1,
			"active_vend": 0,
		}
		for fieldname in (
			"address",
			"brand_description",
			"brand_name",
			"city",
			"email_id",
			"first_name",
			"instagram",
			"last_name",
			"notes",
			"phone_number",
			"postal_code",
			"province",
			"website",
			"bank_account_number",
			"bank_institution_number",
			"bank_transit_number",
			"company_name",
			"e_transfer_email",
			"gst",
			"gst_number",
			"payment_method",
			"consignor_category",
		):
			values[fieldname] = self.get(fieldname)
		rate = self.get("consignor_rate")
		values["consignor_rate"] = 50 if rate is None or rate == "" else rate

		# Only link a new or existing website user; never change a staff account.
		user = None
		if frappe.db.exists("User", self.email_id):
			existing_user = frappe.get_doc("User", self.email_id)
			if existing_user.user_type == "Website User":
				user = existing_user
				if "Consignor" not in [r.role for r in user.roles]:
					user.add_roles("Consignor")
			else:
				frappe.msgprint(
					_("User {0} is a Desk user, so no portal user was linked.").format(self.email_id)
				)
		else:
			user = frappe.get_doc(
				{
					"doctype": "User",
					"email": self.email_id,
					"first_name": self.first_name,
					"last_name": self.last_name,
					"phone": self.phone_number,
					"send_welcome_email": 1 if has_outgoing_email() else 0,
					"user_type": "Website User",
					"roles": [{"role": "Consignor"}],
				}
			)
			user.insert(ignore_permissions=True)

		if user and not frappe.db.exists("Store Consignor", {"portal_user": user.name}):
			values["portal_user"] = user.name
			values["cosignor_portal_access"] = 1

		consignor_doc = frappe.get_doc(values)
		consignor_doc.insert(ignore_permissions=True)

		self.db_set("consignor_id", consignor_doc.name, update_modified=False)
		self.db_set("application_status", "Consignor Created", update_modified=False)
		frappe.msgprint(_("Consignor '{0}' created successfully!").format(self.brand_name))
		return consignor_doc.name
