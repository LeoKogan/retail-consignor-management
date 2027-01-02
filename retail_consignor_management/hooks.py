from . import __version__ as app_version

app_name = "retail_consignor_management"
app_title = "Retail Consignor Management"
app_publisher = "Nardo"
app_description = "Consignor Management System for ERPNext"
app_email = "leo@nardo.ca"
app_license = "MIT"
app_logo_url = "/assets/retail_consignor_management/images/retail_consignor_management.svg"

add_to_apps_screen = [
	{
		"name": "retail_consignor_management",
		"logo": "/assets/retail_consignor_management/images/retail_consignor_management.svg",
		"title": "Retail Consignor Management",
		"route": "/desk/consignor",
		"has_permission": "retail_consignor_management.permissions.check_app_permission",
	}
]

# koganyyc01 / 2026-08-22 — portal foundation hooks

before_install = "retail_consignor_management.install.before_install"
before_migrate = "retail_consignor_management.install.before_migrate"
after_install = "retail_consignor_management.install.after_install"
after_migrate = "retail_consignor_management.install.after_migrate"
after_sync = "retail_consignor_management.install.after_sync"

# This app's entries in the menu that Retail Store shows on every page.
retail_menu_items = ["retail_consignor_management.menu.get_menu_items"]

# Consigned products in the store counts of the Retail Store app (/inventory-count).
retail_inventory_count_handlers = ["retail_consignor_management.inventory_count"]

update_website_context = [
	"retail_consignor_management.portal.update_website_context",
	"retail_consignor_management.branding.update_website_context",
	"retail_consignor_management.assets.update_website_context",
]
jinja = {
	"methods": [
		"retail_consignor_management.assets.consignor_asset",
		"retail_consignor_management.report_stock.consignor_report_stock",
		"retail_consignor_management.report_stock.consignor_report_print",
		"retail_consignor_management.report_stock.consignor_report_money",
		"retail_consignor_management.branding.consignor_branding",
		"retail_consignor_management.applicant_links.instagram_link",
		"retail_consignor_management.applicant_links.website_link",
		"retail_consignor_management.applicant_links.etsy_link",
		"retail_consignor_management.applicant_links.facebook_link",
		"retail_consignor_management.applicant_links.tiktok_link",
	]
}

# retail_store brings hrms. It is a bare app name: Frappe reads "owner/repo" as an app called "retail-store".
required_apps = ["frappe", "erpnext", "retail_store"]

# Only consignors' website logins land on the portal. role_home_page would also send
# Administrator there, who holds every role. Staff home pages belong to the retail app.
before_request = ["retail_consignor_management.permissions.send_consignor_to_portal"]
get_website_user_home_page = "retail_consignor_management.permissions.get_website_user_home_page"

permission_query_conditions = {
    "Store Consignor": "retail_consignor_management.permissions.pqc_store_consignor",
    "Consignor Product": "retail_consignor_management.permissions.pqc_product",
    "Consignor Dropoff": "retail_consignor_management.permissions.pqc_dropoff",
    "Consignor Sales Report": "retail_consignor_management.permissions.pqc_sales_report",
    "Consignor Return": "retail_consignor_management.permissions.pqc_return",
    "Consignor Ledger Entry": "retail_consignor_management.permissions.pqc_ledger",
    "Consignor Fee": "retail_consignor_management.permissions.pqc_fee",
    "Consignor Adjustment": "retail_consignor_management.permissions.pqc_adjustment",
    "Consignor Product Sale": "retail_consignor_management.permissions.pqc_product_sale",
    "Consignor Payout": "retail_consignor_management.permissions.pqc_payout",
    "Consignor Applicant": "retail_consignor_management.permissions.pqc_applicant",
    "Consignor Batch Payout": "retail_consignor_management.permissions.pqc_batch_payout",
}

has_permission = {
    "File": "retail_consignor_management.contract.has_file_permission",
    "Store Consignor": "retail_consignor_management.permissions.has_permission",
    "Consignor Product": "retail_consignor_management.permissions.has_permission",
    "Consignor Dropoff": "retail_consignor_management.permissions.has_permission",
    "Consignor Sales Report": "retail_consignor_management.permissions.has_permission",
    "Consignor Return": "retail_consignor_management.permissions.has_permission",
    "Consignor Ledger Entry": "retail_consignor_management.permissions.has_permission",
    "Consignor Fee": "retail_consignor_management.permissions.has_permission",
    "Consignor Adjustment": "retail_consignor_management.permissions.has_permission",
    "Consignor Product Sale": "retail_consignor_management.permissions.has_permission",
    "Consignor Payout": "retail_consignor_management.permissions.has_permission",
    "Consignor Applicant": "retail_consignor_management.permissions.has_permission",
    "Consignor Batch Payout": "retail_consignor_management.permissions.has_permission",
}

# Fixtures moved here from the retail app (LeoKogan/retail):
# Custom Fields Consignor Product.item and Consignor Product.product_id; Property
# Setters for the hidden legacy Consignor Product external product ID, and
# Consignor Product search fields.
# Item.product_id (permanent External POS/Shopify product reference) and the Item
# Property Setters (Item named from item_code, searchable by product_id) are owned by
# retail_store since 2027-01-01 and are no longer shipped here. Dropping them from the
# fixtures does not delete the existing records on a site.
# Export only these records. Do not export unrelated Custom Fields from the site.
fixtures = [
    {
        "dt": "Custom Field",
        "filters": [
            [
                "name",
                "in",
                [
                    "Item-consignor_products_section",
                    "Item-consignor_products_html",
                    "Consignor Product-item",
                    "Consignor Product-product_id",
                    "Consignor Dropoff-custom_target_warehouse",
                    "Consignor Dropoff-custom_stock_entry",
                    "Consignor Adjustment-custom_source_warehouse",
                    "Consignor Adjustment-custom_stock_entry",
                    "Stock Entry-custom_dropoff",
                    "Stock Entry-custom_consignor_adjustment",
                    "Bank Account-custom_payout_file_section",
                    "Bank Account-custom_originator_id",
                    "Bank Account-custom_originator_short_name",
                    "Bank Account-custom_originator_long_name",
                    "Bank Account-custom_institution_number",
                    "Bank Account-custom_payout_file_column",
                    "Bank Account-custom_etransfer_agreement_id",
                    "Bank Account-custom_file_creation_number",
                    "Bank Account-custom_eft_file_date",
                    "Bank Account-custom_eft_due_date",
                    "Bank Account-custom_eft_data_centre",
                    "Bank Account-custom_eft_service_id",
                ],
            ]
        ],
    },
    {
        "dt": "Property Setter",
        "filters": [
            [
                "name",
                "in",
                [
                    "Consignor Product-external_product_id-hidden",
                    "Consignor Product-main-search_fields",
                ],
            ]
        ],
    },
    {
        "dt": "Notification",
        "filters": [
            [
                "name",
                "in",
                [
                    "New Consignor Application",
                    "Consignment Application Confirmation",
                    "Consignor Applicant Rejected",
                ],
            ]
        ],
    },
    {
        "dt": "Number Card",
        "filters": [
            ["module", "=", "Retail Consignor Management"]
        ],
    },
    {
        "dt": "Workspace Link",
        "filters": [
            ["name", "=", "Stock-Consignor Product"]
        ],
    },
    {
        "dt": "Dashboard Chart",
        "filters": [
            ["module", "=", "Retail Consignor Management"]
        ],
    },
    {
        "dt": "Email Template",
        "filters": [
            ["name", "=", "Contract to New Consignor"]
        ],
    },
]

website_route_rules = [
	{"from_route": "/consignor-home", "to_route": "consignor_home"},
	{"from_route": "/consignor-applicant-thanks", "to_route": "consignor_applicant_thanks"},
	{"from_route": "/consignor-contract-sign", "to_route": "consignor_contract_sign"},
	{"from_route": "/consignor-applicants", "to_route": "consignor_applicants"},
	{"from_route": "/consignor-details", "to_route": "consignor_details"},
	{"from_route": "/consignor-products", "to_route": "consignor_products"},
	{"from_route": "/consignor-products-create", "to_route": "consignor_products_create"},
	{"from_route": "/consignor-products-edit", "to_route": "consignor_products_edit"},
	{"from_route": "/consignor-dropoff", "to_route": "consignor_dropoff"},
	{"from_route": "/consignor-return", "to_route": "consignor_return"},
	{"from_route": "/consignor-adjustments", "to_route": "consignor_adjustments"},
	{"from_route": "/consignor-transfer", "to_route": "consignor_adjustments"},
	{"from_route": "/consignor-ledger", "to_route": "consignor_ledger"},
	{"from_route": "/consignor-payout", "to_route": "consignor_payout"},
	{"from_route": "/consignor-fees", "to_route": "consignor_fees"},
	{"from_route": "/consignor-sales", "to_route": "consignor_sales"},
	{"from_route": "/consignor-monthly-report", "to_route": "consignor_monthly_report"},
	{"from_route": "/consignor-monthly-report-detail/<report_number>", "to_route": "consignor_monthly_report"},
	{"from_route": "/consignor-send-reports", "to_route": "consignor_send_reports"},
	{"from_route": "/consignor-product-sales", "to_route": "consignor_sales"},
]

# Desk PDF downloads inline local assets so they do not fetch host_name.
override_whitelisted_methods = {
	"frappe.utils.print_format.download_pdf": "retail_consignor_management.print_pdf.download_pdf",
}

# Desk and the portal share the same consignor status colours.
extend_bootinfo = "retail_consignor_management.statuses.extend_bootinfo"

# Portal website assets
web_include_css = [
	"/assets/retail_consignor_management/css/consignor_portal.css"
]
web_include_js = [
	"/assets/retail_consignor_management/js/consignor_portal.js"
]


# Consignment drop-offs and returns. Posting ERPNext stock is enabled in
# Consignor Settings or with the site_config flag dropoff_posts_stock.
# POS/Sales Invoice integration: post consignment sales to the consignor ledger.
doc_events = {
	"Consignor Dropoff": {
		"before_validate": "retail_consignor_management.consignment_dropoff.set_default_dropoff_warehouse",
		"on_submit": "retail_consignor_management.consignment_dropoff.post_dropoff_stock",
		"on_cancel": "retail_consignor_management.consignment_dropoff.reverse_dropoff_stock",
	},
	"Stock Entry": {
		"on_submit": "retail_consignor_management.outlets.record_transfer",
		"on_cancel": "retail_consignor_management.outlets.record_transfer",
	},
	"Consignor Adjustment": {
		"before_validate": "retail_consignor_management.consignment_dropoff.set_default_adjustment_warehouse",
		"on_submit": "retail_consignor_management.consignment_dropoff.post_adjustment_stock",
		"on_cancel": "retail_consignor_management.consignment_dropoff.reverse_adjustment_stock",
	},
	"Company": {
		"after_insert": "retail_consignor_management.install.on_company_created",
	},
	"Store Credit Entry": {
		"on_submit": "retail_consignor_management.store_credit.on_credit_entry",
	},
	"POS Invoice": {
		"on_submit": "retail_consignor_management.pos_integration.on_pos_invoice_submit",
		"on_cancel": "retail_consignor_management.pos_integration.on_pos_invoice_cancel",
	},
	"Sales Invoice": {
		"on_submit": "retail_consignor_management.pos_integration.on_sales_invoice_submit",
		"on_cancel": "retail_consignor_management.pos_integration.on_sales_invoice_cancel",
	},
}

doctype_js = {
	"Consignor Dropoff": ["public/js/consignment_warehouse_default.js", "public/js/consignor_products_only.js"],
	"Consignor Return": ["public/js/consignment_warehouse_default.js", "public/js/consignor_products_only.js"],
	"Consignor Adjustment": ["public/js/consignment_warehouse_default.js", "public/js/consignor_products_only.js"],
}

# Scheduled tasks for consignment management
scheduler_events = {
	"daily": [
		"retail_consignor_management.retail_consignor_management.scheduled_tasks.process_consignment_pricing",
		"retail_consignor_management.rent.charge_rent",
		"retail_consignor_management.report_emails.send_scheduled_reports",
		"retail_consignor_management.stock_check.check_daily",
	],
	"hourly": [
		# Sends the weekly Consignor Product Health email on its day and hour, if turned on.
		"retail_consignor_management.consignor_health.run_hourly",
	],
	"cron": {
		# Frappe cron uses the site's System Settings time zone. Check every 15 minutes around the
		# turn of the month; the job itself runs on the 1st from 5:00 AM in the store's time zone
		# (America/Edmonton, unless consignor_store_time_zone is set in site config), once a month.
		"*/15 * 1,2,28-31 * *": [
			"retail_consignor_management.report_emails.create_monthly_reports",
		],
	},
}

welcome_email = "retail_consignor_management.welcome.welcome_subject"

# Help menu links
help_menu = [
	{"label": "Report Bug", "url": "https://github.com/LeoKogan/retail-consignor-management/issues/new?template=bug_report.yml", "target": "_blank"},
	{"label": "Request Feature", "url": "https://github.com/LeoKogan/retail-consignor-management/issues/new?template=feature_request.yml", "target": "_blank"},
	{"label": "Support on Ko-fi", "url": "https://ko-fi.com/leonardokogan", "target": "_blank"},
]
