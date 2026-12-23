import unittest

from courtmon.form_registry import FieldRule, SnapshotError, sanitize_snapshot, validate_registry

APPROVED = {"id": ["caseForm", "court", "description"], "option_value": ["civil"], "option_text": ["Гражданское"], "static_text": ["Суд"], "maxlength": ["100"]}
BASE = '<form id="caseForm"><label for="court">Суд</label><input id="court" type="text" required maxlength="100"><textarea id="description">SECRET FREE TEXT</textarea></form>'

class FormRegistryTests(unittest.TestCase):
    def test_strips_hostile_content(self):
        raw = '''<html><head><script>SECRET_SCRIPT</script><base href="https://evil.invalid/SECRET_URL"><style>SECRET_STYLE</style></head>
        <body><form id="caseForm" action="/post?csrf=SECRET_CSRF">
        <input type="hidden" name="token" value="SECRET_TOKEN">
        <label for="court">Суд</label><input id="court" type="text" required value="SECRET_INPUT" onfocus="SECRET_JS" data-email="SECRET_DATA">
        <textarea id="description">SECRET_TEXT <script>SECRET_INNER</script></textarea>
        <div id="SECRET_ID"><label for="SECRET_ID">SECRET_PERSON</label><a href="/case/SECRET_LINK">SECRET_LINK_TEXT</a></div>
        <select name="SECRET_NAME"><option value="civil">Гражданское</option><option value="SECRET_OPTION" selected>SECRET_OPTION_TEXT</option></select>
        <!-- SECRET_COMMENT --><template>SECRET_TEMPLATE</template><iframe src="http://evil.invalid/SECRET_URL"></iframe></form></body></html>'''
        result = sanitize_snapshot(raw, APPROVED)
        self.assertNotIn("SECRET", result)
        self.assertNotIn("action=", result)
        self.assertNotIn("href=", result)
        self.assertNotIn("selected=", result)
        self.assertIn('for="court"', result)
        self.assertIn('<option value="civil">Гражданское</option>', result)
        self.assertIn('for="cm-redacted-1"', result)

    def test_empty_manifest(self):
        result = sanitize_snapshot(BASE)
        self.assertNotIn("caseForm", result)
        self.assertNotIn("description", result)
        self.assertNotIn("SECRET", result)
        self.assertNotIn("Суд", result)

    def test_success_and_deterministic_digest(self):
        fixture = sanitize_snapshot(BASE, APPROVED)
        rule = FieldRule("court_name", "id", "court", "input", "text")
        digest = validate_registry(fixture, "caseForm", [rule])
        self.assertEqual(len(digest), 64)
        self.assertEqual(digest, validate_registry(fixture, "caseForm", [rule]))

    def test_unknown_required_field(self):
        fixture = sanitize_snapshot(BASE.replace("</form>", '<input name="unknown" required></form>'), APPROVED)
        with self.assertRaisesRegex(SnapshotError, "Unknown required field"):
            validate_registry(fixture, "caseForm", [FieldRule("court_name", "id", "court", "input", "text")])

    def test_duplicate_selector(self):
        fixture = sanitize_snapshot(BASE.replace("</form>", '<input id="court" required></form>'), APPROVED)
        with self.assertRaisesRegex(SnapshotError, "missing or ambiguous"):
            validate_registry(fixture, "caseForm", [FieldRule("court_name", "id", "court", "input", "text")])

    def test_type_or_required_drift(self):
        for changed in [BASE.replace('type="text"', 'type="date"'), BASE.replace(" required", ""), BASE.replace(" required", " readonly required")]:
            fixture = sanitize_snapshot(changed, APPROVED)
            with self.assertRaisesRegex(SnapshotError, "changed or not writable"):
                validate_registry(fixture, "caseForm", [FieldRule("court_name", "id", "court", "input", "text")])

    def test_invalid_markup_and_manifest(self):
        for raw in ["<div>", "<form><div></form>", "<form><div/></form>"]:
            with self.assertRaises(SnapshotError):
                sanitize_snapshot(raw)
        with self.assertRaises(SnapshotError):
            sanitize_snapshot(BASE, {"id": ["not a valid id"]})

    def test_no_alias_as_live_selector(self):
        fixture = sanitize_snapshot(BASE, APPROVED)
        with self.assertRaisesRegex(SnapshotError, "Invalid or duplicate"):
            validate_registry(fixture, "caseForm", [FieldRule("court_name", "id", "cm-redacted-1", "input", "text")])

    def test_inactive_ancestor_not_writable(self):
        fixture = sanitize_snapshot(BASE.replace('<input id="court"', '<fieldset disabled><input id="court"').replace('<textarea', '</fieldset><textarea'), APPROVED)
        with self.assertRaisesRegex(SnapshotError, "changed or not writable"):
            validate_registry(fixture, "caseForm", [FieldRule("court_name", "id", "court", "input", "text")])

    def test_unreviewed_select_values_rejected(self):
        raw = '<form id="caseForm"><select id="court" required><option value="civil">Гражданское</option></select></form>'
        rule = FieldRule("court", "id", "court", "select", option_values=("civil",))
        self.assertEqual(len(validate_registry(sanitize_snapshot(raw, APPROVED), "caseForm", [rule])), 64)
        changed = raw.replace("</select>", '<option value="secret">SECRET</option></select>')
        with self.assertRaisesRegex(SnapshotError, "options changed"):
            validate_registry(sanitize_snapshot(changed, APPROVED), "caseForm", [rule])

    def test_selected_only_reviewed_static_options(self):
        raw = '<select><option value="civil" selected>Гражданское</option><option value="secret" selected>SECRET</option></select>'
        result = sanitize_snapshot(raw, APPROVED)
        self.assertEqual(result.count("selected="), 1)
        self.assertNotIn("secret", result.lower())

    def test_external_required_control_in_both_orders(self):
        field = '<input form="caseForm" id="court" required>'
        form = '<form id="caseForm"></form>'
        rule = FieldRule("court", "id", "court", "input", "text")
        for raw in (field + form, form + field, '<form>' + field + '</form>' + form):
            fixture = sanitize_snapshot(raw, APPROVED)
            with self.assertRaisesRegex(SnapshotError, "Unknown required field"):
                validate_registry(fixture, "caseForm", [])
            self.assertEqual(len(validate_registry(fixture, "caseForm", [rule])), 64)

    def test_explicit_owner_overrides_nesting_without_disclosure(self):
        for owner in ('form="SECRET_ACCOUNT"', 'form=""', 'form'):
            fixture = sanitize_snapshot(BASE.replace(' required', ' required ' + owner), APPROVED)
            self.assertNotIn("SECRET", fixture)
            with self.assertRaisesRegex(SnapshotError, "missing or ambiguous"):
                validate_registry(fixture, "caseForm", [FieldRule("court", "id", "court", "input", "text")])

    def test_duplicate_owner_id(self):
        fixture = sanitize_snapshot('<div id="caseForm"></div>' + BASE, APPROVED)
        with self.assertRaisesRegex(SnapshotError, "Form missing or ambiguous"):
            validate_registry(fixture, "caseForm", [FieldRule("court", "id", "court", "input", "text")])

    def test_unavailable_options(self):
        rule = FieldRule("court", "id", "court", "select", option_values=("civil",))
        for attrs in ("disabled", "hidden", 'aria-hidden="true"'):
            for tag in ("option", "optgroup"):
                raw = ('<form id="caseForm"><select id="court" required><optgroup>'
                       '<option value="civil"></option></optgroup></select></form>')
                fixture = sanitize_snapshot(raw.replace("<" + tag, "<" + tag + " " + attrs), APPROVED)
                with self.assertRaisesRegex(SnapshotError, "options changed"):
                    validate_registry(fixture, "caseForm", [rule])

    def test_multiple_requires_explicit_review(self):
        raw = '<form id="caseForm"><select id="court" required multiple><option value="civil"></option></select></form>'
        for multiple in (True, False):
            rule = FieldRule("court", "id", "court", "select", option_values=("civil",), multiple=multiple)
            fixture = sanitize_snapshot(raw if multiple else raw.replace(" multiple", ""), APPROVED)
            self.assertEqual(len(validate_registry(fixture, "caseForm", [rule])), 64)
            changed = FieldRule("court", "id", "court", "select", option_values=("civil",), multiple=not multiple)
            with self.assertRaisesRegex(SnapshotError, "changed or not writable"):
                validate_registry(fixture, "caseForm", [changed])


    def test_stripped_hidden_ancestors_do_not_make_controls_writable(self):
        rule = FieldRule("court", "id", "court", "input", "text")
        for wrapper in ("details", "custom-panel", "aside"):
            for attrs in ("hidden", 'aria-hidden="true"'):
                for nested in ('<div>{}</div>', '<custom-inner>{}</custom-inner>'):
                    raw = ('<form id="caseForm"><' + wrapper + ' ' + attrs + '>' +
                           nested.format('<input id="court" required>') +
                           '</' + wrapper + '></form>')
                    fixture = sanitize_snapshot(raw, APPROVED)
                    with self.subTest(wrapper=wrapper, attrs=attrs, nested=nested):
                        with self.assertRaisesRegex(SnapshotError, "changed or not writable"):
                            validate_registry(fixture, "caseForm", [rule])
        visible = '<form id="caseForm"><custom-panel><input id="court" required></custom-panel></form>'
        self.assertEqual(len(validate_registry(sanitize_snapshot(visible, APPROVED), "caseForm", [rule])), 64)

    def test_stripped_hidden_optgroup_wrapper_keeps_options_unavailable(self):
        rule = FieldRule("court", "id", "court", "select", option_values=("civil",))
        raw = ('<form id="caseForm"><select id="court" required>'
               '<custom-panel hidden><option value="civil"></option></custom-panel>'
               '</select></form>')
        with self.assertRaisesRegex(SnapshotError, "options changed"):
            validate_registry(sanitize_snapshot(raw, APPROVED), "caseForm", [rule])

    def test_duplicate_field_id_outside_form_or_on_dropped_tag(self):
        rule = FieldRule("court", "id", "court", "input", "text")
        for marker in ('<input id="court">', '<div id="court"></div>',
                       '<custom-panel id="court"></custom-panel>',
                       '<img id="court" src="SECRET_URL">', '<script id="court">SECRET_JS</script>'):
            for raw in (BASE + marker, marker + BASE):
                fixture = sanitize_snapshot(raw, APPROVED)
                self.assertNotIn("SECRET", fixture)
                with self.subTest(marker=marker, raw_order=raw.startswith(BASE)):
                    with self.assertRaisesRegex(SnapshotError, "missing or ambiguous"):
                        validate_registry(fixture, "caseForm", [rule])
        fixture = sanitize_snapshot('<custom-panel id="caseForm"></custom-panel>' + BASE, APPROVED)
        with self.assertRaisesRegex(SnapshotError, "Form missing or ambiguous"):
            validate_registry(fixture, "caseForm", [rule])


if __name__ == "__main__":
    unittest.main()
