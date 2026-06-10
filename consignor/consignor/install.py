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
        return

    # Define load order (dependencies first)
    fixture_files = [
        "workflow.json",
        "notification.json",
        "consignor_fees.json",
    ]

    for fixture_file in fixture_files:
        file_path = os.path.join(fixtures_path, fixture_file)
        if os.path.exists(file_path):
            load_fixture_file(file_path)


def load_fixture_file(file_path):
    """Load a single fixture file."""
    try:
        with open(file_path, "r") as f:
            data = json.load(f)

        if not isinstance(data, list):
            data = [data]

        for record in data:
            insert_record(record)

        frappe.db.commit()
        print(f"Loaded fixture: {os.path.basename(file_path)}")

    except Exception as e:
        frappe.log_error(
            message=f"Error loading fixture {file_path}: {str(e)}",
            title="Fixture Load Error"
        )


def insert_record(record):
    """Insert a single record, skipping if it already exists."""
    doctype = record.get("doctype")
    if not doctype:
        return

    # Determine the document name based on doctype
    name = None
    if doctype == "Workflow":
        name = record.get("workflow_name")
    elif doctype == "Notification":
        name = record.get("name")
    elif doctype == "Consignor Fees":
        name = record.get("fee_name")
    else:
        name = record.get("name")

    # Skip if already exists
    if name and frappe.db.exists(doctype, name):
        return

    try:
        doc = frappe.get_doc(record)
        doc.flags.ignore_permissions = True
        doc.flags.ignore_links = True
        doc.insert()
    except frappe.DuplicateEntryError:
        pass
    except Exception as e:
        frappe.log_error(
            message=f"Error inserting {doctype} '{name}': {str(e)}",
            title="Fixture Insert Error"
        )
