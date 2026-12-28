# koganyyc01 portal-experience-v1
from retail_consignor_management.portal import require_consignor_user, apply_portal_context

def get_context(context):
    consignor = require_consignor_user()
    apply_portal_context(context, consignor)
