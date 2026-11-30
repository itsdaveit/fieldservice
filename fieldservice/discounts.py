# Copyright (c) 2026, itsdave GmbH and contributors
# For license information, please see license.txt

import json

import frappe
from frappe import _
from frappe.utils import cint, escape_html, flt
from frappe.utils.number_format import NumberFormat

REASON_DOCTYPE = "Service Report Discount Reason"
DISCOUNT_FIELDS = ("discount", "discount_percentage", "discount_reason", "discount_remark")


def print_language():
	return frappe.db.get_single_value("System Settings", "language") or frappe.local.lang


def format_percentage(value):
	text = "%g" % flt(value)
	number_format = frappe.db.get_default("number_format") or "#,###.##"
	try:
		decimal_separator = NumberFormat.from_string(number_format).decimal_separator
	except KeyError:
		decimal_separator = "."
	return text.replace(".", decimal_separator or ".")


def get_reason_print_text(reason):
	if not reason:
		return ""
	values = frappe.db.get_value(REASON_DOCTYPE, reason, ["title", "print_text"], as_dict=True)
	if not values:
		return reason
	return (values.print_text or "").strip() or values.title


def build_discount_note(row):
	percentage = flt(row.discount_percentage)
	if not cint(row.discount) or percentage <= 0:
		return None
	lang = print_language()
	if percentage >= 100:
		note = _("Free of charge", lang=lang)
	else:
		note = _("Discount {0} %", lang=lang).format(format_percentage(percentage))
	reason_text = get_reason_print_text(row.discount_reason)
	if reason_text:
		note += ": " + reason_text
	remark = (row.discount_remark or "").strip()
	if remark:
		note += " - " + remark
	return note


def normalize_work_discount(report_doc):
	for row in report_doc.get("work") or []:
		if not cint(row.discount):
			row.discount = 0
			row.discount_percentage = 0
			row.discount_reason = None
			row.discount_remark = None
			row.discount_note = None
			continue
		if not flt(row.discount_percentage) and row.discount_reason:
			row.discount_percentage = flt(
				frappe.db.get_value(REASON_DOCTYPE, row.discount_reason, "default_percentage")
			)
		row.discount_note = build_discount_note(row)


def check_work_discount(report_doc):
	errors = []
	for row in report_doc.get("work") or []:
		if not cint(row.discount):
			continue
		if not row.discount_reason:
			errors.append(_("Discount reason missing. Work Item No.: {}").format(row.idx))
		elif not frappe.db.get_value(REASON_DOCTYPE, row.discount_reason, "enabled"):
			errors.append(
				_("Discount reason {0} is disabled. Work Item No.: {1}").format(row.discount_reason, row.idx)
			)
		percentage = flt(row.discount_percentage)
		if percentage <= 0 or percentage > 100:
			errors.append(
				_("Discount must be greater than 0 and at most 100 %. Work Item No.: {}").format(row.idx)
			)
	return errors


def active_delivery_note(report_doc):
	if not report_doc.get("delivery_note"):
		return None
	docstatus = frappe.db.get_value("Delivery Note", report_doc.delivery_note, "docstatus")
	if docstatus is None or cint(docstatus) == 2:
		return None
	return report_doc.delivery_note


def discount_changed(report_doc):
	before = report_doc.get_doc_before_save()
	if not before:
		return False
	old_rows = {row.name: row for row in before.get("work") or []}
	for row in report_doc.get("work") or []:
		old = old_rows.get(row.name)
		for fieldname in DISCOUNT_FIELDS:
			old_value = old.get(fieldname) if old else None
			if fieldname in ("discount", "discount_percentage"):
				if flt(old_value) != flt(row.get(fieldname)):
					return True
			elif (old_value or "") != (row.get(fieldname) or ""):
				return True
	return False


def assert_discount_editable(report_doc):
	delivery_note = active_delivery_note(report_doc)
	if delivery_note and discount_changed(report_doc):
		frappe.throw(
			_("Discounts cannot be changed because delivery note {0} already exists. Cancel it first.").format(
				delivery_note
			)
		)


@frappe.whitelist()
def set_work_discount(
	service_report, rows=None, discount=1, discount_reason=None, discount_percentage=None, discount_remark=None
):
	doc = frappe.get_doc("Service Report", service_report)
	doc.check_permission("write")
	if doc.docstatus != 1:
		frappe.throw(_("Only submitted service reports can be changed this way."))
	delivery_note = active_delivery_note(doc)
	if delivery_note:
		frappe.throw(
			_("Discounts cannot be changed because delivery note {0} already exists. Cancel it first.").format(
				delivery_note
			)
		)

	if doc.delivery_note:
		doc.delivery_note = None
		doc.status = "Submitted"

	if isinstance(rows, str):
		rows = json.loads(rows) if rows.strip() else []
	selected = set(rows or [])
	targets = [row for row in doc.work if not selected or row.name in selected]
	if not targets:
		frappe.throw(_("No work positions selected."))

	for row in targets:
		if cint(discount):
			row.discount = 1
			row.discount_reason = discount_reason
			row.discount_percentage = flt(discount_percentage)
			row.discount_remark = discount_remark
		else:
			row.discount = 0

	normalize_work_discount(doc)
	errors = check_work_discount(doc)
	if errors:
		frappe.throw("<br>".join(errors))
	doc.save()
	return len(targets)


def get_work_discount(work_position):
	if not work_position or not cint(work_position.get("discount")):
		return 0
	return min(max(flt(work_position.get("discount_percentage")), 0), 100)


def apply_work_discount(dn_item, work_position):
	percentage = get_work_discount(work_position)
	if not percentage:
		return
	dn_item.discount_percentage = percentage
	dn_item.service_report_discount_reason = work_position.discount_reason
	note = work_position.discount_note or build_discount_note(work_position)
	base = dn_item.description or frappe.db.get_value("Item", dn_item.item_code, "description") or ""
	if note:
		dn_item.description = base + "<br><b>" + escape_html(note) + "</b>"
	if percentage >= 100:
		dn_item.ignore_surcharges = 1


def restore_delivery_note_discounts(delivery_note, report_doc):
	work_positions = {row.name: row for row in report_doc.get("work") or []}
	rows_by_name = {row.name: row for row in delivery_note.items}
	restored = False
	for item in delivery_note.items:
		if not item.get("service_report_discount_reason"):
			continue
		key = item.get("against_service_report_item") or item.get("custom_created_from_service_report_item")
		if key in rows_by_name:
			key = rows_by_name[key].get("against_service_report_item")
		percentage = get_work_discount(work_positions.get(key))
		if not percentage:
			continue
		item.pricing_rules = ""
		item.discount_percentage = percentage
		item.discount_amount = 0
		item.margin_type = None
		item.margin_rate_or_amount = 0
		item.rate = 0
		restored = True
	if restored:
		delivery_note.ignore_pricing_rule = 1
		delivery_note.set(
			"pricing_rules",
			[
				d
				for d in delivery_note.get("pricing_rules") or []
				if not rows_by_name.get(d.child_docname, frappe._dict()).get("service_report_discount_reason")
			],
		)
	return restored
