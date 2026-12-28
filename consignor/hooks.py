from . import __version__ as app_version

app_name = "consignor"
app_title = "Consignor"
app_publisher = "Nardo"
app_description = "Consignor Management System for ERPNext"
app_email = "leo@nardo.ca"
app_license = "MIT"

# koganyyc01 / 2026-08-22 — portal foundation hooks

after_install = "consignor.install.after_install"
after_migrate = "consignor.install.after_migrate"

role_home_page = {
    "Consignor": "consignor/home"
}

permission_query_conditions = {
    "Store Consignor": "consignor.permissions.pqc_store_consignor",
    "Consignor Product": "consignor.permissions.pqc_product",
    "Consignor Dropoff": "consignor.permissions.pqc_dropoff",
    "Consignor Sales Report": "consignor.permissions.pqc_sales_report",
    "Consignor Return": "consignor.permissions.pqc_return",
    "Consignor Ledger Entry": "consignor.permissions.pqc_ledger",
    "Consignor Payment": "consignor.permissions.pqc_payment",
}

has_permission = {
    "Store Consignor": "consignor.permissions.has_permission",
    "Consignor Product": "consignor.permissions.has_permission",
    "Consignor Dropoff": "consignor.permissions.has_permission",
    "Consignor Sales Report": "consignor.permissions.has_permission",
    "Consignor Return": "consignor.permissions.has_permission",
    "Consignor Ledger Entry": "consignor.permissions.has_permission",
    "Consignor Payment": "consignor.permissions.has_permission",
}

# Fixtures moved here from the retail app (LeoKogan/retail):
# Custom Fields Item.product_id (permanent Lightspeed/Shopify product reference),
# Consignor Product.item and Consignor Product.product_id; Property Setters so
# Item is named from item_code (SKU) and searchable by product_id, the hidden
# legacy Consignor Product.vend_product_id, and Consignor Product search fields.
# Export only these records. Do not export unrelated Custom Fields from the site.
fixtures = [
    {
        "dt": "Custom Field",
        "filters": [
            [
                "name",
                "in",
                [
                    "Item-product_id",
                    "Consignor Product-item",
                    "Consignor Product-product_id",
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
                    "Item-main-autoname",
                    "Item-main-search_fields",
                    "Consignor Product-vend_product_id-hidden",
                    "Consignor Product-main-search_fields",
                ],
            ]
        ],
    },
]
