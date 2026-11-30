# -*- coding: utf-8 -*-
# Copyright (c) 2019, itsdve GmbH and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
from datetime import datetime
import frappe
from frappe.model.document import Document
from frappe import _
from frappe.contacts.doctype.address.address import get_address_display
from fieldservice.api import get_amount_of_hours
from fieldservice.validation import validate_service_report
from fieldservice.review_pipeline import build_default_pipeline
from fieldservice.references import sync_references
from fieldservice.discounts import assert_discount_editable, normalize_work_discount

FOLLOW_UP_FIELDS = (
	"company",
	"customer",
	"customer_name",
	"report_type",
	"employee",
	"employee_name",
	"customer_address",
	"filter_address_by_customer",
	"address_display",
	"contact_person",
	"filter_contact_by_customer",
	"contact_email",
	"titel",
	"auftrag",
	"externe_auftragsnummer",
)

FOLLOW_UP_REFERENCE_FIELDS = (
	"source",
	"source_type",
	"document_type",
	"document_name",
	"external_id",
	"external_entry",
	"subject",
)

MAX_CHAIN_LENGTH = 200


class ServiceReport(Document):
	def validate(self):
		normalize_work_discount(self)
		assert_discount_editable(self)

	def before_update_after_submit(self):
		normalize_work_discount(self)
		assert_discount_editable(self)

	def before_insert(self):
		# An amendment continues the chain of the report it replaces
		if self.amended_from and not self.previous_report:
			self.previous_report = frappe.db.get_value("Service Report", self.amended_from, "previous_report")

	def on_submit(self):
		self.status = "Submitted"
		self.save()
	
	def before_submit(self):
		# Skip review if flag is set (user chose to skip in confirm dialog)
		if not self.flags.get("skip_review"):
			self._run_review_pipeline()

		# Use the new validation function with throw_errors=True
		validate_service_report(self, throw_errors=True)

	def _run_review_pipeline(self):
		"""Run the review pipeline and apply or present corrections."""
		import json

		settings = frappe.get_single("Fieldservice Settings")
		review_mode = getattr(settings, "review_mode", "Off")
		if review_mode == "Off":
			return

		pipeline = build_default_pipeline(self)
		results = pipeline.run()
		fixes = pipeline.get_fixes()

		if not fixes:
			return

		if review_mode == "Auto-Apply":
			applied = pipeline.apply_auto_fixes()
			if applied:
				messages = [r.message for r in applied]
				frappe.msgprint(
					_("Beschreibungen automatisch korrigiert:") + "<br>" + "<br>".join(messages),
					indicator="green",
					alert=True
				)

		elif review_mode == "Confirm":
			frappe.throw(
				msg=json.dumps([r.to_dict() for r in fixes], ensure_ascii=False),
				title="review_required",
				exc=frappe.ValidationError
			)
	
	def before_save(self):
		# Skip validation warnings during timer start/stop
		if not self.flags.get("skip_validation"):
			# Use the new validation function with throw_errors=False
			errors = validate_service_report(self, throw_errors=False)

			# Display warnings if any
			if errors:
				warning_message = _("Warning: The following issues were found:") + "<br>"
				warning_message += "<br>".join(errors)
				warning_message += "<br><br>" + _("You can save the document, but these issues must be fixed before submission.")
				frappe.msgprint(warning_message, indicator="orange", alert=True)
		
		# Populate address display if address is set
		if self.customer_address:
			self.address_display = get_address_display(self.customer_address)
		elif not self.customer_address:
			self.address_display = ""

		# Collect references named on work positions
		sync_references(self)

		# Calculate hours
		hours_list = []
		for workposition in self.work:
			if workposition.begin and workposition.end:
				hours = get_amount_of_hours(workposition.begin, workposition.end)
				workposition.hours = hours 
				hours_list.append(hours)
		hours_sum = sum(hours_list)
		self.hours_sum = hours_sum


@frappe.whitelist()
def start_timer(service_report):
	report_doc = frappe.get_doc("Service Report", service_report)
	if report_doc.status == "Draft":
		report_doc.timer_start = datetime.now()
		report_doc.status = "Started"
		report_doc.flags.skip_validation = True
		report_doc.save()
	else:
		frappe.throw("Timer is not stopped. Can`t start the timmer.")


@frappe.whitelist()
def stop_timer(service_report, description):
	report_doc = frappe.get_doc("Service Report", service_report)
	if report_doc.status == "Started":
		duration = datetime.now() -  report_doc.timer_start
		work_doc = frappe.get_doc({
			"doctype": "Service Report Work",
			"begin": report_doc.timer_start,
			"end": datetime.now(),
			"description": description if description != """<div class="ql-editor read-mode"><p><br></p></div>""" else _("Entry created by timer. Replace with work description."),
			"service_type" : report_doc.report_type,
			"address": report_doc.customer_address
			})
		report_doc.append("work", work_doc)
		for work in report_doc.work:
			if work == work_doc:
				num_work = work.idx
				if num_work == 1 and work.service_type == "On-Site Service":
					work.travel_charges = 1
		report_doc.timer_start = ""
		report_doc.status = "Draft"
		report_doc.flags.skip_validation = True
		report_doc.save()

	else:
		frappe.throw("Timer is not started. Can`t stop the timmer.")

@frappe.whitelist()
def toggle_timer(service_report):
	report_doc = frappe.get_doc("Service Report", service_report)
	if report_doc.status == "Started":
		description = _("Entry created by List View button. Replace with work description.")
		stop_timer(service_report, description)
		return "Timer stopped"
	if report_doc.status == "Draft":
		start_timer(service_report)
		return "Timer started" 
@frappe.whitelist()
def run_review(service_report):
	"""Run review pipeline and return fixes as JSON. Called from button."""
	import json
	from fieldservice.review_pipeline import build_default_pipeline

	doc = frappe.get_doc('Service Report', service_report)
	pipeline = build_default_pipeline(doc)
	results = pipeline.run()
	fixes = pipeline.get_fixes()

	if not fixes:
		frappe.msgprint(_('Keine Korrekturen nötig.'), indicator='green')
		return []

	return [r.to_dict() for r in fixes]

@frappe.whitelist()
def apply_review(service_report, fixes, all_decisions=None):
	"""Apply review fixes and log AI review decisions."""
	import json

	# Reload to avoid deadlock with run_llm_review's save
	doc = frappe.get_doc('Service Report', service_report)
	doc.reload()
	if isinstance(fixes, str):
		fixes = json.loads(fixes)

	import re
	applied = 0
	for fix in fixes:
		field = fix.get('field', '')
		suggested = fix.get('suggested_value')
		if not suggested:
			continue

		if field == 'titel':
			doc.titel = suggested
			applied += 1
		elif field == 'report_type':
			doc.report_type = suggested
			applied += 1
		else:
			m = re.match(r'work\[(\d+)\]\.(description|service_type)', field)
			if m:
				idx = int(m.group(1))
				attr = m.group(2)
				if idx < len(doc.work):
					setattr(doc.work[idx], attr, suggested)
					applied += 1

	# Update the most recent pending AI review entry with user decisions
	if all_decisions:
		decisions = json.loads(all_decisions) if isinstance(all_decisions, str) else all_decisions
		user_decisions = json.dumps({
			'decisions': [{
				'field': d.get('fix', {}).get('field', ''),
				'accepted': d.get('accepted'),
				'custom_text': d.get('custom_text')
			} for d in decisions]
		}, ensure_ascii=False)

		accepted_count = sum(1 for d in decisions if d.get('accepted') is True)
		rejected_count = sum(1 for d in decisions if d.get('accepted') is False)
		hint_count = sum(1 for d in decisions if d.get('accepted') is None)

		# Find the last pending review entry and update it
		last_review = None
		for review in reversed(doc.ai_reviews or []):
			if 'pending_user_decision' in (review.user_decisions or ''):
				last_review = review
				break

		if last_review:
			last_review.user_decisions = user_decisions
			last_review.applied_count = accepted_count
			last_review.rejected_count = rejected_count
			last_review.hint_count = hint_count
		else:
			# No pending entry found — create a new one
			settings = frappe.get_single('Fieldservice Settings')
			doc.append('ai_reviews', {
				'timestamp': frappe.utils.now(),
				'ai_model': getattr(settings, 'ai_model', '') or '',
				'review_data': json.dumps({'fixes': [d.get('fix', {}) for d in decisions]}, ensure_ascii=False),
				'user_decisions': user_decisions,
				'applied_count': accepted_count,
				'rejected_count': rejected_count,
				'hint_count': hint_count,
			})

	doc.flags.skip_validation = True
	doc.save()

	if applied:
		frappe.msgprint(
			_('{0} Beschreibung(en) korrigiert.').format(applied),
			indicator='green'
		)

	return applied

@frappe.whitelist()
def run_llm_review(service_report):
	"""Run LLM-based text correction on a Service Report."""
	from fieldservice.review_pipeline import build_default_pipeline, LLMTextCorrectionStep

	settings = frappe.get_single('Fieldservice Settings')
	if not getattr(settings, 'enable_ai_review', False):
		frappe.throw(_('KI-Review ist nicht aktiviert. Bitte in den Fieldservice Settings aktivieren.'))

	api_key = settings.get_password('ai_api_key')
	if not api_key:
		frappe.throw(_('Kein Anthropic API Key hinterlegt. Bitte in den Fieldservice Settings eintragen.'))

	doc = frappe.get_doc('Service Report', service_report)

	# Run deterministic steps first and apply them
	pipeline = build_default_pipeline(doc)
	pipeline.run()
	applied = pipeline.apply_auto_fixes()

	# Save if deterministic fixes were applied
	if applied:
		doc.flags.skip_validation = True
		doc.save()

	# Run LLM step
	model = getattr(settings, 'ai_model', None) or 'claude-sonnet-4-6'
	system_prompt = getattr(settings, 'ai_system_prompt', None) or ''

	step = LLMTextCorrectionStep(api_key, model, system_prompt)
	results = step.execute(doc, pipeline.results)

	# Log the query even if no corrections were suggested
	import json
	result_dicts = [r.to_dict() for r in results]
	review_data = json.dumps({'fixes': result_dicts}, ensure_ascii=False)

	# Count suggestions and hints
	suggestion_count = sum(1 for r in results if r.change_type in ('suggestion', 'auto_fix'))
	hint_count = sum(1 for r in results if r.change_type == 'hint')

	# Always log the AI query
	doc.append('ai_reviews', {
		'timestamp': frappe.utils.now(),
		'ai_model': model,
		'review_data': review_data,
		'user_decisions': json.dumps({
			'decisions': [],
			'note': 'no_corrections_needed' if not results else 'pending_user_decision'
		}, ensure_ascii=False),
		'applied_count': 0,
		'rejected_count': suggestion_count,  # default: all rejected until user decides
		'hint_count': hint_count,
	})
	doc.flags.skip_validation = True
	doc.save()

	if not results:
		frappe.msgprint(_('Keine KI-Korrekturen nötig.'), indicator='green')
		return []

	return result_dicts


@frappe.whitelist()
def make_follow_up_report(source_name):
	source = frappe.get_doc("Service Report", source_name)
	source.check_permission("read")
	if source.docstatus != 1:
		frappe.throw(_("A follow-up report can only be created from a submitted service report."))

	target = frappe.new_doc("Service Report")
	for fieldname in FOLLOW_UP_FIELDS:
		target.set(fieldname, source.get(fieldname))
	target.previous_report = source.name
	for row in source.references:
		target.append("references", {f: row.get(f) for f in FOLLOW_UP_REFERENCE_FIELDS})
	return target


@frappe.whitelist()
def get_report_chain(service_report):
	frappe.has_permission("Service Report", "read", service_report, throw=True)

	root = service_report
	seen = {root}
	while len(seen) < MAX_CHAIN_LENGTH:
		previous = frappe.db.get_value("Service Report", root, "previous_report")
		if not previous or previous in seen:
			break
		seen.add(previous)
		root = previous

	children = {}
	names = {root}
	level = [root]
	while level and len(names) < MAX_CHAIN_LENGTH:
		rows = frappe.get_all(
			"Service Report",
			filters={"previous_report": ["in", level]},
			fields=["name", "previous_report"],
			order_by="creation asc",
		)
		level = []
		for row in rows:
			if row.name in names:
				continue
			names.add(row.name)
			children.setdefault(row.previous_report, []).append(row.name)
			level.append(row.name)

	if len(names) < 2:
		return []

	details = {
		r.name: r
		for r in frappe.get_all(
			"Service Report",
			filters={"name": ["in", list(names)]},
			fields=["name", "titel", "status", "docstatus", "hours_sum", "delivery_note", "creation"],
		)
	}
	periods = {
		r.parent: r
		for r in frappe.db.sql(
			"""select parent, min(begin) as period_start, max(`end`) as period_end
			from `tabService Report Work` where parenttype = 'Service Report' and parent in %(names)s
			group by parent""",
			{"names": list(names)},
			as_dict=True,
		)
	}

	chain = []

	def walk(name, depth):
		if name not in details:
			return
		row = details[name]
		period = periods.get(name) or {}
		chain.append(
			{
				"name": name,
				"depth": depth,
				"titel": row.titel,
				"status": row.status,
				"docstatus": row.docstatus,
				"hours_sum": row.hours_sum,
				"delivery_note": row.delivery_note,
				"period_start": period.get("period_start") or row.creation,
				"period_end": period.get("period_end"),
			}
		)
		for child in children.get(name, []):
			walk(child, depth + 1)

	walk(root, 0)
	return chain
