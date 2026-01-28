# Copyright (c) 2025, Nardo and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import today
import re


class ConsignorApplicant(Document):
    def validate(self):
        """Validate phone number, postal code, Instagram, and website formats."""
        self.validate_phone_number()
        self.validate_mobile_number()
        self.validate_postal_code()
        self.validate_instagram()
        self.validate_website()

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
            frappe.throw(_("Phone number cannot be empty."))

        # Remove spaces, parentheses, dashes, and +1 prefix
        sanitized = re.sub(r'[\s()\-]', '', self.phone_number)
        sanitized = re.sub(r'^\+1', '', sanitized)

        if not re.match(r'^\d{10}$', sanitized):
            frappe.throw(_("Phone number should contain exactly 10 digits (222-333-4444 or +1-222-333-4444)."))

        self.phone_number = f"+1-{sanitized[:3]}-{sanitized[3:6]}-{sanitized[6:10]}"

    def validate_mobile_number(self):
        """Validate and format mobile number, defaulting to phone number if empty."""
        mobile_to_format = self.mobile_number if self.mobile_number and self.mobile_number.strip() else self.phone_number

        if not mobile_to_format:
            frappe.throw(_("Mobile number cannot be empty."))

        # Remove spaces, parentheses, dashes, and +1 prefix
        sanitized = re.sub(r'[\s()\-]', '', mobile_to_format)
        sanitized = re.sub(r'^\+1', '', sanitized)

        if not re.match(r'^\d{10}$', sanitized):
            frappe.throw(_("Mobile number should contain exactly 10 digits (222-333-4444 or +1-222-333-4444)."))

        self.mobile_number = f"+1-{sanitized[:3]}-{sanitized[3:6]}-{sanitized[6:10]}"

    def validate_postal_code(self):
        """Validate Canadian postal code format (A1A 1A1)."""
        if not self.postal_code:
            frappe.throw(_("Postal code cannot be empty."))

        self.postal_code = self.postal_code.upper()
        pattern = r'^[A-Z]\d[A-Z]\s*\d[A-Z]\d$'

        if not re.match(pattern, self.postal_code):
            frappe.throw(_("Postal code should be in the format A1A 1A1."))

    def validate_instagram(self):
        """Validate Instagram handle format."""
        if self.instagram and self.instagram.strip():
            pattern = r'^@?[a-zA-Z0-9._]*$'
            if not re.match(pattern, self.instagram):
                frappe.throw(_("Instagram Handle {0} cannot contain special characters.").format(self.instagram))

    def validate_website(self):
        """Validate and normalize website URL."""
        if self.website and self.website.strip():
            website = self.website.strip()

            # Add http:// if no protocol specified
            if not re.match(r'^https?://', website, re.IGNORECASE):
                website = 'http://' + website

            # Basic URL validation pattern
            pattern = r'^(https?://)?((([a-z\d]([a-z\d-]*[a-z\d])*)\.)+[a-z]{2,}|((\d{1,3}\.){3}\d{1,3}))(:\d+)?(/[-a-z\d%_.~+]*)*(\?[;&a-z\d%_.~+=-]*)?(#[-a-z\d_]*)?$'

            if not re.match(pattern, website, re.IGNORECASE):
                frappe.throw(_("Website URL {0} is not in the correct format.").format(website))

            self.website = website

    def send_contract_email(self):
        """Send contract PDF to applicant when status changes to 'Contract Sent'."""
        today_date = today()

        # Get email template
        template = frappe.get_doc("Email Template", "Contract to New Consignor")

        if template.use_html:
            email_content = frappe.render_template(
                template.response_html,
                {"first_name": self.first_name}
            )
        else:
            email_content = frappe.render_template(
                template.response,
                {"first_name": self.first_name}
            )

        subject = f"{today_date} {self.brand_name} Contract for Review"
        pdf_name = f"{today_date}_{self.brand_name}_Contract.pdf"

        # Generate PDF
        pdf_output = frappe.get_print(
            doctype="Consignor Applicant",
            name=self.name,
            print_format="Consignor Applicant Contract",
            as_pdf=True,
            no_letterhead=0
        )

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
        # Create Brand
        brand_doc = frappe.get_doc({
            "doctype": "Brand",
            "brand": self.brand_name,
            "description": self.brand_description
        })
        brand_doc.insert(ignore_permissions=True)

        # Generate prefix from brand name initials
        brand_name = self.brand_name or ""
        names = brand_name.split()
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
            "notes": self.notes,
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
            "consignor_rate": getattr(self, 'consignor_rate', None),
            "enabled": 1,
            "active": 1
        })
        consignor_doc.insert(ignore_permissions=True)

        # Create User for portal access
        user_doc = frappe.get_doc({
            "doctype": "User",
            "email": self.email_id,
            "first_name": self.first_name,
            "last_name": self.last_name,
            "phone": self.phone_number,
            "send_welcome_email": 1
        })
        user_doc.insert(ignore_permissions=True)

        # Add Consignor User role
        user_doc.add_roles("Consignor User")

        frappe.msgprint(_("A user was created with email {0}").format(self.email_id))

        # Update application status
        self.application_status = "Consignor Created"
