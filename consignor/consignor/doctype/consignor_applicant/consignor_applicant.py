# Copyright (c) 2025, Nardo and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import today
import re


class ConsignorApplicant(Document):
    def validate(self):
        """Validate all fields and show all errors at once."""
        errors = []

        # Validate and format phone number
        phone_error = self.validate_phone_number()
        if phone_error:
            errors.append(phone_error)

        # Validate and format postal code
        postal_error = self.validate_postal_code()
        if postal_error:
            errors.append(postal_error)

        # Validate Instagram handle
        instagram_error = self.validate_instagram()
        if instagram_error:
            errors.append(instagram_error)

        # Validate and format website
        website_error = self.validate_website()
        if website_error:
            errors.append(website_error)

        # Validate GST number
        gst_error = self.validate_gst_number()
        if gst_error:
            errors.append(gst_error)

        # Validate payment method fields
        payment_errors = self.validate_payment_info()
        if payment_errors:
            errors.extend(payment_errors)

        # Throw all errors at once
        if errors:
            frappe.throw("<br>".join(errors), title=_("Validation Error"))

    def on_update(self):
        """Handle status changes - send contract or create consignor."""
        if self.has_value_changed("application_status"):
            if self.application_status == "Contract Sent":
                self.send_contract_email()
            elif self.application_status == "Accepted":
                self.create_consignor()

    def validate_phone_number(self):
        """Validate and format phone number to +1-XXX-XXX-XXXX format."""
        if not self.phone_number or not self.phone_number.strip():
            return _("Phone number cannot be empty.")

        sanitized = re.sub(r'[\s()\-]', '', self.phone_number)
        sanitized = re.sub(r'^\+1', '', sanitized)

        if not re.match(r'^\d{10}$', sanitized):
            return _("Phone number should contain exactly 10 digits (e.g., 403-555-1234).")

        self.phone_number = f"+1-{sanitized[:3]}-{sanitized[3:6]}-{sanitized[6:10]}"
        return None

    def validate_postal_code(self):
        """Validate Canadian postal code format (A1A 1A1)."""
        if not self.postal_code:
            return _("Postal code cannot be empty.")

        postal = self.postal_code.upper().replace(' ', '')
        if not re.match(r'^[A-Z]\d[A-Z]\d[A-Z]\d$', postal):
            return _("Postal code should be in the format A1A 1A1.")

        self.postal_code = f"{postal[:3]} {postal[3:]}"
        return None

    def validate_instagram(self):
        """Validate Instagram handle format."""
        if self.instagram and self.instagram.strip():
            if not re.match(r'^@?[a-zA-Z0-9._]*$', self.instagram):
                return _("Instagram handle '{0}' cannot contain special characters.").format(self.instagram)
        return None

    def validate_website(self):
        """Validate and normalize website URL."""
        if not self.website or not self.website.strip():
            return None

        website = self.website.strip()
        if not re.match(r'^https?://', website, re.IGNORECASE):
            website = 'http://' + website

        pattern = r'^(https?://)?((([a-z\d]([a-z\d-]*[a-z\d])*)\.)+[a-z]{2,}|((\d{1,3}\.){3}\d{1,3}))(:\d+)?(/[-a-z\d%_.~+]*)*(\?[;&a-z\d%_.~+=-]*)?(#[-a-z\d_]*)?$'
        if not re.match(pattern, website, re.IGNORECASE):
            return _("Website URL '{0}' is not in the correct format.").format(website)

        self.website = website
        return None

    def validate_gst_number(self):
        """Validate GST/HST Business Number format if collecting GST."""
        if self.gst == 'yes':
            if not self.gst_number:
                return _("GST/HST Business Number is required when you collect GST.")

            gst = self.gst_number.upper().replace(' ', '')
            if not re.match(r'^\d{9}RT\d{4}$', gst):
                return _("GST/HST Business Number should be in format: 123456789 RT0001")

            self.gst_number = f"{gst[:9]} {gst[9:11]}{gst[11:]}"
        return None

    def validate_payment_info(self):
        """Validate payment method fields including e-transfer email and bank info."""
        errors = []
        payment_method = getattr(self, 'payment_method', None)

        if payment_method == 'e-transfer':
            e_transfer_email = getattr(self, 'e_transfer_email', None)
            if not e_transfer_email:
                errors.append(_("E-transfer email is required for e-transfer payments."))
            elif not re.match(r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$', e_transfer_email):
                errors.append(_("E-transfer email '{0}' is not a valid email address.").format(e_transfer_email))

        elif payment_method == 'EFT':
            institution = getattr(self, 'bank_institution_number', None)
            transit = getattr(self, 'bank_transit_number', None)
            account = getattr(self, 'bank_account_number', None)

            if not institution or not re.match(r'^\d{3}$', str(institution)):
                errors.append(_("Bank Institution Number must be exactly 3 digits."))
            if not transit or not re.match(r'^\d{5}$', str(transit)):
                errors.append(_("Bank Transit Number must be exactly 5 digits."))
            if not account or not re.match(r'^\d{7,12}$', str(account)):
                errors.append(_("Bank Account Number must be 7-12 digits."))

        return errors if errors else None

    def send_contract_email(self):
        """Send contract PDF to applicant when status changes to 'Contract Sent'."""
        try:
            template = frappe.get_doc("Email Template", "Contract to New Consignor")
        except frappe.DoesNotExistError:
            frappe.log_error(
                message="Email Template 'Contract to New Consignor' not found",
                title="Send Contract Email Failed"
            )
            frappe.msgprint(_("Email template not found. Please create 'Contract to New Consignor' template."))
            return

        today_date = today()

        if template.use_html:
            email_content = frappe.render_template(
                template.response_html,
                {"first_name": self.first_name, "doc": self}
            )
        else:
            email_content = frappe.render_template(
                template.response,
                {"first_name": self.first_name, "doc": self}
            )

        subject = f"{today_date} {self.brand_name} Contract for Review"
        pdf_name = f"{today_date}_{self.brand_name}_Contract.pdf"

        try:
            pdf_output = frappe.get_print(
                doctype="Consignor Applicant",
                name=self.name,
                print_format="Consignor Applicant Contract",
                as_pdf=True,
                no_letterhead=0
            )
        except Exception as e:
            frappe.log_error(
                message=f"Failed to generate PDF: {str(e)}",
                title="Send Contract Email Failed"
            )
            frappe.msgprint(_("Failed to generate contract PDF. Check print format exists."))
            return

        attachments = [{
            'fname': pdf_name,
            'fcontent': pdf_output
        }]

        frappe.sendmail(
            recipients=self.email_id,
            subject=subject,
            message=email_content,
            attachments=attachments,
            now=True
        )

        frappe.msgprint(_("Contract sent to {0}").format(self.email_id))

    def create_consignor(self):
        """Create Brand, Store Consignor, and User when application is accepted."""
        # Check if consignor already exists
        if frappe.db.exists("Store Consignor", {"email_id": self.email_id}):
            frappe.msgprint(_("Store Consignor with email {0} already exists.").format(self.email_id))
            return

        # Create Brand if it doesn't exist
        if not frappe.db.exists("Brand", self.brand_name):
            brand_doc = frappe.get_doc({
                "doctype": "Brand",
                "brand": self.brand_name,
                "description": self.brand_description
            })
            brand_doc.insert(ignore_permissions=True)
            frappe.msgprint(_("Brand '{0}' created.").format(self.brand_name))

        # Generate prefix from brand name initials
        names = (self.brand_name or "").split()
        prefix = "".join([name[:1].upper() for name in names if name])

        # Create Store Consignor
        consignor_doc = frappe.get_doc({
            "doctype": "Store Consignor",
            "address": self.address,
            "brand_description": self.brand_description,
            "brand_name": self.brand_name,
            "city": self.city,
            "email_id": self.email_id,
            "first_name": self.first_name,
            "instagram": self.instagram,
            "last_name": self.last_name,
            "notes": getattr(self, 'notes', None),
            "phone_number": self.phone_number,
            "postal_code": self.postal_code,
            "province": self.province,
            "website": self.website,
            "bank_account_number": getattr(self, 'bank_account_number', None),
            "bank_institution_number": getattr(self, 'bank_institution_number', None),
            "bank_transit_number": getattr(self, 'bank_transit_number', None),
            "company_name": getattr(self, 'company_name', None),
            "e_transfer_email": getattr(self, 'e_transfer_email', None),
            "gst": getattr(self, 'gst', None),
            "gst_number": getattr(self, 'gst_number', None),
            "payment_method": getattr(self, 'payment_method', None),
            "prefix": prefix,
            "consignor_vend_id": self.email_id,
            "consignor_rate": getattr(self, 'consignor_rate', 50),
            "enabled": 1,
            "active": 1
        })
        consignor_doc.insert(ignore_permissions=True)

        # Create User for portal access if doesn't exist
        if not frappe.db.exists("User", self.email_id):
            user_doc = frappe.get_doc({
                "doctype": "User",
                "email": self.email_id,
                "first_name": self.first_name,
                "last_name": self.last_name,
                "phone": self.phone_number,
                "send_welcome_email": 1,
                "user_type": "Website User"
            })
            user_doc.insert(ignore_permissions=True)
            user_doc.add_roles("Consignor User")
            frappe.msgprint(_("User account created with email {0}").format(self.email_id))
        else:
            # Add role to existing user
            user = frappe.get_doc("User", self.email_id)
            user.add_roles("Consignor User")
            frappe.msgprint(_("Consignor User role added to existing user {0}").format(self.email_id))

        # Link consignor to applicant
        frappe.db.set_value("Consignor Applicant", self.name, "consignor_id", consignor_doc.name)

        # Update status to Consignor Created (use db.set_value to avoid recursion)
        frappe.db.set_value(
            "Consignor Applicant",
            self.name,
            "application_status",
            "Consignor Created",
            update_modified=True
        )

        frappe.msgprint(_("Consignor '{0}' created successfully!").format(self.brand_name))
