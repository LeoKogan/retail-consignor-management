# Copyright (c) 2026, Nardo and contributors
"""Inline local print assets so PDF rendering does not fetch the public site URL.

Frappe expands relative asset URLs with site_config host_name. The PDF renderer
then downloads those files over HTTP. When the bench cannot reach that address,
generation hangs until the request times out. Reading the files from disk and
embedding them avoids that fetch. Hostnames are never hard-coded: any URL whose
path is a local /assets, /files or /private/files resource is treated as local.
"""

import base64
import mimetypes
import os
import re
from urllib.parse import unquote, urlparse

import frappe

LOCAL_PATH_RE = re.compile(r"^/(?:assets|files|private/files)/")
ATTR_URL_RE = re.compile(
	r"""(?P<prefix>\b(?:href|src)\s*=\s*)(?P<quote>["']?)(?P<url>[^"'\s>]+)(?P=quote)""",
	re.I,
)
CSS_URL_RE = re.compile(r"""url\(\s*(?P<quote>["']?)(?P<url>[^"')]+)(?P=quote)\s*\)""", re.I)
LINK_RE = re.compile(r"<link\b[^>]*>", re.I)
SCRIPT_RE = re.compile(r"<script\b[^>]*>.*?</script>", re.S | re.I)
IMG_RE = re.compile(r"<img\b[^>]*>", re.I)
HTTP_URL_RE = re.compile(r"""https?://[^\s"'<>)]+""", re.I)


def local_asset_path(url):
	"""Return the site path for a local asset URL, or None."""
	url = (url or "").strip()
	if not url or url.startswith(("data:", "mailto:", "tel:", "#", "javascript:")):
		return None
	parsed = urlparse(url)
	path = unquote(parsed.path or "")
	if not path.startswith("/"):
		path = "/" + path
	if LOCAL_PATH_RE.match(path):
		return path.split("?")[0]
	return None


def _sites_path():
	local = getattr(frappe, "local", None)
	return getattr(local, "sites_path", None) or os.path.abspath("sites")


def _site_name():
	local = getattr(frappe, "local", None)
	return getattr(local, "site", None) or ""


def _safe_file(root, relative):
	root = os.path.realpath(root)
	path = os.path.normpath(os.path.join(root, relative))
	if path == root or path.startswith(root + os.sep):
		return path
	return None


def resolve_local_file(path):
	"""Find a readable file for a local /assets, /files or /private/files path."""
	path = local_asset_path(path) or path
	if not path:
		return None
	sites = _sites_path()
	site = _site_name()
	candidates = []
	if path.startswith("/assets/"):
		# assets/<app> are links into the apps, so check the address, not the real path
		root = os.path.realpath(os.path.join(sites, "assets"))
		file = os.path.normpath(os.path.join(root, path[len("/assets/") :]))
		if file.startswith(root + os.sep) and os.path.isfile(file):
			return file
		return None
	relative = path.lstrip("/")
	if path.startswith("/private/files/"):
		candidates.extend(
			[
				os.path.join(sites, site, relative) if site else None,
				os.path.join(sites, relative),
			]
		)
	elif path.startswith("/files/"):
		candidates.extend(
			[
				os.path.join(sites, site, "public", relative) if site else None,
				os.path.join(sites, "public", relative),
				os.path.join(sites, relative),
			]
		)
	for candidate in candidates:
		if not candidate:
			continue
		safe = _safe_file(sites, os.path.relpath(candidate, sites)) if os.path.isabs(candidate) else None
		check = safe or candidate
		if os.path.isfile(check):
			return check
	getter = getattr(frappe, "get_site_path", None)
	if callable(getter):
		try:
			if path.startswith("/private/files/"):
				found = getter("private", "files", path[len("/private/files/") :])
			else:
				found = getter("public", "files", path[len("/files/") :])
			if found and os.path.isfile(found):
				return found
		except Exception:
			pass
	return None


def _read_bytes(path):
	file = resolve_local_file(path)
	if not file:
		return None
	with open(file, "rb") as handle:
		return handle.read()


def data_uri_for(path):
	raw = _read_bytes(path)
	if raw is None:
		return None
	mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
	return "data:{0};base64,{1}".format(mime, base64.b64encode(raw).decode("ascii"))


def _inline_css(css):
	def replace(match):
		url = match.group("url").strip()
		path = local_asset_path(url)
		if not path:
			return match.group(0) if url.startswith("data:") else "none"
		uri = data_uri_for(path)
		return "url({0})".format(uri) if uri else "none"

	return CSS_URL_RE.sub(replace, css)


def _stylesheet(match):
	tag = match.group(0)
	href = re.search(r"""href=["']?([^"'\s>]+)""", tag)
	if "stylesheet" not in tag.lower() or not href:
		return tag
	url = href.group(1)
	path = local_asset_path(url)
	if not path:
		# Drop remote stylesheets that would make the PDF renderer wait on the network.
		return "" if url.startswith(("http://", "https://", "//")) else tag
	raw = _read_bytes(path)
	if raw is None:
		return ""
	css = _inline_css(raw.decode("utf-8", errors="replace"))
	return "<style>" + css.replace("</", "<\\/") + "</style>"


def _image(match):
	tag = match.group(0)
	src = re.search(r"""src\s*=\s*["']?([^"'\s>]+)""", tag, re.I)
	if not src:
		return tag
	url = src.group(1)
	if url.startswith("data:"):
		return tag
	path = local_asset_path(url)
	if not path:
		return tag
	uri = data_uri_for(path)
	if not uri:
		return re.sub(r"""src\s*=\s*["']?[^"'\s>]+["']?""", 'src=""', tag, count=1, flags=re.I)
	return tag[: src.start(1)] + uri + tag[src.end(1) :]


def _rewrite_attr(match):
	url = match.group("url")
	path = local_asset_path(url)
	if not path:
		return match.group(0)
	uri = data_uri_for(path)
	if not uri:
		return match.group("prefix") + match.group("quote") + match.group("quote")
	return match.group("prefix") + match.group("quote") + uri + match.group("quote")


def inline_page_assets(html):
	"""Put local stylesheets and images inside the HTML and drop scripts.

	The PDF tool runs on the server and downloads linked files from the address
	the person typed. A server can't always reach itself there (Docker, port
	forwarding), and then the PDF fails after a long wait.
	"""
	html = html or ""
	html = SCRIPT_RE.sub("", html)
	html = LINK_RE.sub(_stylesheet, html)
	html = IMG_RE.sub(_image, html)
	html = ATTR_URL_RE.sub(_rewrite_attr, html)

	def css_block(match):
		return match.group(1) + _inline_css(match.group(2)) + match.group(3)

	html = re.sub(r"(<style\b[^>]*>)(.*?)(</style>)", css_block, html, flags=re.S | re.I)
	return strip_site_asset_urls(html)


def strip_site_asset_urls(html):
	"""Drop leftover http(s) URLs that point at this site's local assets."""

	def replace(match):
		url = match.group(0)
		return "" if local_asset_path(url) else url

	return HTTP_URL_RE.sub(replace, html or "")


def site_asset_http_urls(html, host=None):
	"""http(s) asset URLs that a PDF renderer would try to fetch from this site."""
	found = []
	for url in HTTP_URL_RE.findall(html or ""):
		if not local_asset_path(url):
			continue
		if host:
			parsed = urlparse(url)
			if parsed.hostname and parsed.hostname != host and parsed.netloc != host:
				# Still a local asset path; the renderer would fetch whichever host is in the URL.
				pass
		found.append(url)
	return found
