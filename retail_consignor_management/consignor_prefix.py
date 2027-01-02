# Copyright (c) 2026, Nardo and contributors
"""Unique Store Consignor prefixes derived from a brand name.

Prefixes become the start of every new product SKU, so they must stay unique
even when two brands share the same initials. Comparison is case-insensitive.
"""

import re

import frappe
from frappe import _

PREFIX_RE = re.compile(r"^[A-Z0-9]{1,20}$")
MAX_GENERATED_LENGTH = 12


def normalize_prefix(value):
	return re.sub(r"[^A-Za-z0-9]", "", (value or "")).upper()


def brand_letters(brand_name):
	return normalize_prefix(brand_name)


def brand_initials(brand_name):
	parts = re.findall(r"[A-Za-z0-9]+", brand_name or "")
	return "".join(part[0] for part in parts).upper()


def validate_prefix_format(prefix):
	normalized = normalize_prefix(prefix)
	if not PREFIX_RE.fullmatch(normalized):
		frappe.throw(_("Consignor Prefix must be 1 to 20 letters or digits."))
	return normalized


def taken_prefixes(ignore_consignor=None, ignore_applicant=None):
	taken = {}
	for row in frappe.get_all("Store Consignor", fields=["name", "prefix"], limit_page_length=0):
		prefix = (row.get("prefix") or "").strip()
		if prefix and row.get("name") != ignore_consignor:
			taken[prefix.lower()] = ("Store Consignor", row.get("name"))
	for row in frappe.get_all(
		"Consignor Applicant", fields=["name", "consignor_prefix"], limit_page_length=0
	):
		prefix = (row.get("consignor_prefix") or "").strip()
		if prefix and row.get("name") != ignore_applicant:
			taken.setdefault(prefix.lower(), ("Consignor Applicant", row.get("name")))
	return taken


def prefix_owner(prefix, ignore_consignor=None, ignore_applicant=None):
	normalized = (prefix or "").strip()
	if not normalized:
		return None
	return taken_prefixes(ignore_consignor=ignore_consignor, ignore_applicant=ignore_applicant).get(
		normalized.lower()
	)


def assert_prefix_available(prefix, ignore_consignor=None, ignore_applicant=None):
	normalized = validate_prefix_format(prefix)
	owner = prefix_owner(normalized, ignore_consignor=ignore_consignor, ignore_applicant=ignore_applicant)
	if owner:
		frappe.throw(
			_("Consignor Prefix {0} is already used by {1} {2}. Choose a different prefix.").format(
				normalized, owner[0], owner[1]
			)
		)
	return normalized


def candidate_prefixes(brand_name):
	"""Initials first, then more letters from the brand, then a numeric suffix."""
	seen = []

	def add(value):
		value = (value or "")[:MAX_GENERATED_LENGTH]
		if value and value not in seen and PREFIX_RE.fullmatch(value):
			seen.append(value)

	initials = brand_initials(brand_name)
	letters = brand_letters(brand_name)
	add(initials)
	start = max(len(initials), 1)
	for length in range(start, min(len(letters), MAX_GENERATED_LENGTH) + 1):
		add(letters[:length])
	if not seen:
		add("C")
	base = seen[0]
	for number in range(2, 1000):
		suffix = str(number)
		add((base[: MAX_GENERATED_LENGTH - len(suffix)] + suffix)[:MAX_GENERATED_LENGTH])
		if letters:
			add((letters[: MAX_GENERATED_LENGTH - len(suffix)] + suffix)[:MAX_GENERATED_LENGTH])
	return seen


def unique_prefix(brand_name, preferred=None, ignore_consignor=None, ignore_applicant=None):
	"""Return a prefix that is free, preferring a staff override when it is still unique."""
	taken = taken_prefixes(ignore_consignor=ignore_consignor, ignore_applicant=ignore_applicant)
	if preferred:
		normalized = normalize_prefix(preferred)
		if PREFIX_RE.fullmatch(normalized) and normalized.lower() not in taken:
			return normalized
	for candidate in candidate_prefixes(brand_name):
		if candidate.lower() not in taken:
			return candidate
	frappe.throw(_("Could not generate a unique Consignor Prefix for {0}.").format(brand_name or _("this brand")))
