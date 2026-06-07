# Copyright (c) 2025, Nardo and contributors
# For license information, please see license.txt

import frappe
import re


def get_context(context):
    context.no_cache = 1


def validate(web_form, doc):
    """Validate and format the consignor application form data."""
    errors = []

    # Validate and format phone number
    if doc.phone_number:
        phone = doc.phone_number.strip()
        sanitized = re.sub(r'[\s()\-]', '', phone)
        sanitized = re.sub(r'^\+1', '', sanitized)

        if re.match(r'^\d{10}$', sanitized):
            doc.phone_number = f"+1-{sanitized[:3]}-{sanitized[3:6]}-{sanitized[6:10]}"
        else:
            errors.append("Phone number should contain exactly 10 digits (e.g., 403-555-1234)")
    else:
        errors.append("Phone number is required")

    # Validate and format postal code
    if doc.postal_code:
        postal = doc.postal_code.upper().replace(' ', '')
        if re.match(r'^[A-Z]\d[A-Z]\d[A-Z]\d$', postal):
            doc.postal_code = f"{postal[:3]} {postal[3:]}"
        else:
            errors.append("Postal code should be in the format A1A 1A1")
    else:
        errors.append("Postal code is required")

    # Validate Instagram handle
    if doc.instagram and doc.instagram.strip():
        instagram = doc.instagram.strip()
        if not re.match(r'^@?[a-zA-Z0-9._]+$', instagram):
            errors.append(f"Instagram handle '{instagram}' cannot contain special characters")

    # Validate and format website URL
    if doc.website and doc.website.strip():
        website = doc.website.strip()
        if not re.match(r'^https?://', website, re.IGNORECASE):
            website = 'http://' + website

        url_pattern = r'^(https?://)?(([a-z\d]([a-z\d-]*[a-z\d])*)\.)+[a-z]{2,}(:\d+)?(/[-a-z\d%_.~+]*)*(\?[;&a-z\d%_.~+=-]*)?(#[-a-z\d_]*)?$'
        if re.match(url_pattern, website, re.IGNORECASE):
            doc.website = website
        else:
            errors.append(f"Website URL '{website}' is not in a valid format")

    # Validate email
    if doc.email_id:
        if not re.match(r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$', doc.email_id):
            errors.append("Please enter a valid email address")
    else:
        errors.append("Email address is required")

    # Validate brand description length
    if doc.brand_description:
        if len(doc.brand_description.strip()) < 50:
            errors.append("Brand description must be at least 50 characters")
    else:
        errors.append("Brand description is required")

    # Validate GST number if collecting GST
    if doc.gst == 'yes':
        if doc.gst_number:
            gst = doc.gst_number.upper().replace(' ', '')
            if not re.match(r'^\d{9}RT\d{4}$', gst):
                errors.append("GST/HST Business Number should be in format: 123456789 RT0001")
            else:
                doc.gst_number = f"{gst[:9]} {gst[9:11]}{gst[11:]}"
        else:
            errors.append("GST/HST Business Number is required when you collect GST")

    # Validate payment method fields
    if doc.payment_method == 'e-transfer':
        if not doc.e_transfer_email:
            errors.append("E-transfer email is required for e-transfer payments")
        elif not re.match(r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$', doc.e_transfer_email):
            errors.append("Please enter a valid e-transfer email address")

    elif doc.payment_method == 'EFT':
        if not doc.bank_institution_number or not re.match(r'^\d{3}$', doc.bank_institution_number):
            errors.append("Bank Institution Number must be exactly 3 digits")
        if not doc.bank_transit_number or not re.match(r'^\d{5}$', doc.bank_transit_number):
            errors.append("Bank Transit Number must be exactly 5 digits")
        if not doc.bank_account_number or not re.match(r'^\d{7,12}$', doc.bank_account_number):
            errors.append("Bank Account Number must be 7-12 digits")

    # Throw all errors at once
    if errors:
        frappe.throw("<br>".join(errors))
