# Copyright (c) 2025, Nardo and contributors
# For license information, please see license.txt

import frappe
import re


def get_context(context):
    context.no_cache = 1


def validate_phone_number(phone):
    """Validate Canadian phone number format."""
    if not phone:
        return
    clean_phone = re.sub(r'[\s\-\(\)\.]', '', phone)
    if not re.match(r'^(\+?1)?[2-9]\d{9}$', clean_phone):
        frappe.throw("Please enter a valid Canadian phone number (e.g., 403-555-1234)")


def validate_postal_code(postal_code):
    """Validate Canadian postal code format."""
    if not postal_code:
        return
    clean_postal = postal_code.upper().replace(' ', '')
    if not re.match(r'^[A-Z]\d[A-Z]\d[A-Z]\d$', clean_postal):
        frappe.throw("Please enter a valid Canadian postal code (e.g., A1A 1A1)")


def validate_email(email):
    """Validate email format."""
    if not email:
        return
    if not re.match(r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$', email):
        frappe.throw("Please enter a valid email address")


def validate_instagram(instagram):
    """Validate Instagram handle format."""
    if not instagram:
        return
    if not re.match(r'^@?[a-zA-Z0-9._]{1,30}$', instagram):
        frappe.throw("Please enter a valid Instagram handle (e.g., @yourbrand)")


def validate_website(website):
    """Validate website URL format."""
    if not website:
        return
    if not re.match(r'^https?://[^\s/$.?#].[^\s]*$', website, re.IGNORECASE):
        if not re.match(r'^[a-zA-Z0-9][a-zA-Z0-9-]{0,61}[a-zA-Z0-9]\.[a-zA-Z]{2,}', website):
            frappe.throw("Please enter a valid website URL")


def validate_gst_number(gst_number, collects_gst):
    """Validate GST/HST Business Number if collecting GST.
    Format: 123456789 RT0001 (9-digit BN + RT + 4-digit account)
    """
    if collects_gst == 'yes' and not gst_number:
        frappe.throw("GST/HST Business Number is required when you collect GST")
    if gst_number:
        clean_gst = gst_number.upper().replace(' ', '')
        if not re.match(r'^\d{9}RT\d{4}$', clean_gst):
            frappe.throw("Please enter a valid GST/HST Business Number (e.g., 123456789 RT0001)")


def validate_bank_info(payment_method, institution, transit, account):
    """Validate bank information for EFT payments."""
    if payment_method != 'EFT':
        return

    if not institution or not re.match(r'^\d{3}$', institution):
        frappe.throw("Bank Institution Number must be exactly 3 digits")

    if not transit or not re.match(r'^\d{5}$', transit):
        frappe.throw("Bank Transit Number must be exactly 5 digits")

    if not account or not re.match(r'^\d{7,12}$', account):
        frappe.throw("Bank Account Number must be 7-12 digits")


def validate_etransfer_email(payment_method, etransfer_email):
    """Validate e-transfer email if payment method is e-transfer."""
    if payment_method == 'e-transfer':
        if not etransfer_email:
            frappe.throw("E-transfer Email is required for e-transfer payments")
        validate_email(etransfer_email)


def validate_brand_description(description):
    """Validate brand description has minimum length."""
    if not description:
        frappe.throw("Brand Description is required")
    if len(description.strip()) < 50:
        frappe.throw("Brand Description must be at least 50 characters")
