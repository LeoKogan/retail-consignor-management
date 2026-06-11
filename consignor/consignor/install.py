# Copyright (c) 2025, Nardo and contributors
# For license information, please see license.txt

import frappe
import json
import os


def after_install():
    """Load fixtures after app installation."""
    load_fixtures()


def after_migrate():
    """Load fixtures after migration."""
    load_fixtures()


def load_fixtures():
    """Load all fixture files into the database."""
    app_path = frappe.get_app_path("consignor")
    fixtures_path = os.path.join(app_path, "fixtures")

    if not os.path.exists(fixtures_path):
        frappe.log_error("Fixtures path does not exist", "Fixture Load Error")
        return

    # Define load order (dependencies first)
    fixture_files = [
        # Core system fixtures (no dependencies)
        "workflow.json",
        "notification.json",
        "consignor_fees.json",
        # Location fixtures (may have external dependencies)
        "outlets.json",
        "space_for_rental.json",
        # Application data
        "consignor_applicant.json",
        "store_consignor.json",
        # Dependent data
        "consignor_product.json",
        "consignor_dropoff.json",
        "consignor_sales_report.json",
        "consignor_contract.json",
    ]

    for fixture_file in fixture_files:
        file_path = os.path.join(fixtures_path, fixture_file)
        if os.path.exists(file_path):
            load_fixture_file(file_path)

    frappe.db.commit()


def load_fixture_file(file_path):
    """Load a single fixture file."""
    filename = os.path.basename(file_path)
    try:
        with open(file_path, "r") as f:
            data = json.load(f)

        if not isinstance(data, list):
            data = [data]

        loaded = 0
        skipped = 0
        for record in data:
            result = insert_record(record)
            if result:
                loaded += 1
            else:
                skipped += 1

        if loaded > 0:
            print(f"Loaded {loaded} records from {filename} (skipped {skipped} existing)")

    except Exception as e:
        frappe.log_error(
            message=f"Error loading fixture {filename}: {str(e)}",
            title="Fixture Load Error"
        )
        print(f"Error loading {filename}: {str(e)}")


def insert_record(record):
    """Insert a single record, skipping if it already exists. Returns True if inserted."""
    doctype = record.get("doctype")
    if not doctype:
        return False

    # Determine the document name based on doctype autoname patterns
    name = get_record_name(doctype, record)

    # Skip if already exists
    if name and frappe.db.exists(doctype, name):
        return False

    try:
        doc = frappe.get_doc(record)
        doc.flags.ignore_permissions = True
        doc.flags.ignore_links = True
        doc.flags.ignore_mandatory = True
        doc.insert(ignore_if_duplicate=True)
        return True
    except frappe.DuplicateEntryError:
        return False
    except Exception as e:
        # Log error but continue with other records
        frappe.log_error(
            message=f"Error inserting {doctype} '{name}': {str(e)}",
            title="Fixture Insert Error"
        )
        return False


def get_record_name(doctype, record):
    """Get the expected document name based on doctype naming rules."""
    name_mappings = {
        "Workflow": "workflow_name",
        "Notification": "name",
        "Consignor Fees": "fee_name",
        "Outlets": "outlet_name",
        "Space for Rental": "space_name",
        "Consignor Applicant": "email_id",
        "Store Consignor": "email_id",
        "Consignor Product": "product_sku",
        "Consignor Dropoff": "name",
        "Consignor Sales Report": "name",
        "Consignor Contract": "name",
    }

    field = name_mappings.get(doctype, "name")
    return record.get(field)
