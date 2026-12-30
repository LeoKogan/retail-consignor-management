# koganyyc01 portal-experience-v1
from retail_consignor_management.portal import require_consignor_user, apply_portal_context
from retail_consignor_management.variants import MAX_OPTIONS, get_option_list

def get_context(context):
    consignor = require_consignor_user()
    apply_portal_context(context, consignor)
    context.option_list = get_option_list()
    context.max_options = MAX_OPTIONS
