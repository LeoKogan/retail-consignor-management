from . import __version__ as app_version

app_name = "consignor"
app_title = "Consignor"
app_publisher = "Nardo"
app_description = "Consignor Management System for ERPNext"
app_email = "leo@nardo.ca"
app_license = "MIT"

# App logo for the app switcher
app_logo_url = "/assets/consignor/images/consignor_logo.svg"

# Add module to ERPNext desk
add_to_apps_screen = [
    {
        "name": "consignor",
        "logo": "/assets/consignor/images/consignor_logo.svg",
        "title": "Consignor",
        "route": "/app/consignor"
    }
]

# Website Portal Menu
# -------------------
# Add portal menu items for logged-in consignors

standard_portal_menu_items = [
    {
        "title": "Consignor Portal",
        "route": "/consignor-portal",
        "role": "Customer"
    },
    {
        "title": "My Products",
        "route": "/consignor-portal/products",
        "role": "Customer"
    },
    {
        "title": "Sales Reports",
        "route": "/consignor-portal/sales",
        "role": "Customer"
    },
    {
        "title": "Dropoff History",
        "route": "/consignor-portal/dropoffs",
        "role": "Customer"
    }
]

# Website Route Rules
# -------------------
# Define custom route rules for the website

website_route_rules = [
    {"from_route": "/consignor-application", "to_route": "consignor-application"},
    {"from_route": "/consignor-portal", "to_route": "consignor-portal"},
    {"from_route": "/consignor-portal/<path:app_path>", "to_route": "consignor-portal"},
]

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# app_include_css = "/assets/consignor/css/consignor.css"
# app_include_js = "/assets/consignor/js/consignor.js"

# include js, css files in header of web template
# web_include_css = "/assets/consignor/css/consignor.css"
# web_include_js = "/assets/consignor/js/consignor.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "consignor/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
# doctype_js = {"doctype" : "public/js/doctype.js"}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
#   "Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
#   "methods": "consignor.utils.jinja_methods",
#   "filters": "consignor.utils.jinja_filters"
# }

# Fixtures
# --------
# Fixtures are automatically imported when running bench migrate or bench install-app
# Load order matters for fixtures with dependencies

fixtures = [
    {"dt": "Outlets", "filters": []},
    {"dt": "Consignor Fees", "filters": []},
    {"dt": "Space for Rental", "filters": []},
    {"dt": "Consignor Applicant", "filters": []},
    {"dt": "Store Consignor", "filters": []},
    {"dt": "Consignor Product", "filters": []},
    {"dt": "Consignor Dropoff", "filters": []},
    {"dt": "Consignor Sales Report", "filters": []},
    {"dt": "Consignor Contract", "filters": []},
]

# Installation
# ------------

# before_install = "consignor.install.before_install"
# after_install = "consignor.install.after_install"

# Uninstallation
# ------------

# before_uninstall = "consignor.uninstall.before_uninstall"
# after_uninstall = "consignor.uninstall.after_uninstall"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "consignor.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
#   "Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
#   "Event": "frappe.desk.doctype.event.event.has_permission",
# }

# DocType Class
# ---------------
# Override standard doctype classes

# override_doctype_class = {
#   "ToDo": "custom_app.overrides.CustomToDo"
# }

# Document Events
# ---------------
# Hook on document methods and events

# doc_events = {
#   "*": {
#       "on_update": "method",
#       "on_cancel": "method",
#       "on_trash": "method"
#   }
# }

# Scheduled Tasks
# ---------------

# scheduler_events = {
#   "all": [
#       "consignor.tasks.all"
#   ],
#   "daily": [
#       "consignor.tasks.daily"
#   ],
#   "hourly": [
#       "consignor.tasks.hourly"
#   ],
#   "weekly": [
#       "consignor.tasks.weekly"
#   ],
#   "monthly": [
#       "consignor.tasks.monthly"
#   ],
# }

# Testing
# -------

# before_tests = "consignor.install.before_tests"

# Overriding Methods
# ------------------------------
#
# override_whitelisted_methods = {
#   "frappe.desk.doctype.event.event.get_events": "consignor.event.get_events"
# }
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
#   "Task": "consignor.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]


# User Data Protection
# --------------------

# user_data_fields = [
#   {
#       "doctype": "{doctype_1}",
#       "filter_by": "{filter_by}",
#       "redact_fields": ["{field_1}", "{field_2}"],
#       "partial": 1,
#   },
#   {
#       "doctype": "{doctype_2}",
#       "filter_by": "{filter_by}",
#       "partial": 1,
#   },
#   {
#       "doctype": "{doctype_3}",
#       "strict": False,
#   },
#   {
#       "doctype": "{doctype_4}"
#   }
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
#   "consignor.auth.validate"
# ]
